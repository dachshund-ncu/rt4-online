"""Loopback managed-pilot acceptance on a disposable copy of the full RT4 tree."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
import psutil

from browser_archive import reduce_pair, switch_frame
from browser_flags import PLOT, changed, context
from browser_periodicity import select_trace, wait_fold
from browser_smoke import Browser, PLOTS_READY, free_port, process, wait_for
from browser_ssddr_review import dismiss_calibration_download
from rt4_online import pilot

REPO = Path(__file__).resolve().parents[1]
INTERVAL = 8
BAND = "24.461+0.198/m_band"
RAW = REPO.parent / "ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"


def prepare(browser, url):
    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        const search = document.querySelector('#archive-search');
        search.value = 'g24p461';
        search.dispatchEvent(new Event('input'));
    """)
    key = browser.js("return document.querySelector('[name=dataset_id]').value")
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Archive open failed")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "No live plots")
    size = browser.js(PLOT + "return plot.data.observation_ids.length")
    context(browser)
    browser.click("#flag-selected")
    changed(browser, size - 1)
    browser.js("""
        const p = document.getElementById('polarization');
        p.value = 'V';
        p.dispatchEvent(new Event('change'));
    """)
    browser.until(PLOT + "return plot.data.polarization === 'V'", "Polarization failed")
    browser.zoom_channel(1245)
    for kind in ("spectrum", "light"):
        # The map midpoint can be an unpickable gap after the exclusion.
        browser.heatmap_click(column=(size - 1) // 2, channel=1245, button=2)
        browser.add_sample(kind)
        browser.until(f"return document.querySelector('#{kind}-workspace-tools [data-count]').textContent === '1 curve'",
                      "Missing trace")
    browser.click("#tab-diagnostics")
    browser.until("return !!document.querySelector('#diagnostic-rms-chart').scientificPlot", "No diagnostics")
    browser.click("#tab-dynamic")
    browser.until(PLOTS_READY, "Preview failed")
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    dismiss_calibration_download(browser)
    reduce_pair(browser, RAW)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Viewer did not resume")
    return key, size


SNAPSHOT = PLOT + """
const reducer = parent.document.getElementById('ssddr-frame').contentDocument;
return {revision: document.querySelector('#viewer').dataset.datasetUrl, ids: plot.data.observation_ids,
    selection: plot.selection, range: plot.frame.range, pol: plot.data.polarization,
    flags: document.getElementById('open-archive-flags').textContent,
    traces: ['spectrum-workspace-tools','light-workspace-tools'].map(id =>
        document.querySelector('#'+id+' [data-count]').textContent),
    rms: [...document.getElementById('diagnostic-rms-chart').scientificPlot.traces[0].y],
    scan: reducer.getElementById('work-title').textContent, order: reducer.getElementById('stack-order').textContent,
    disabled: reducer.getElementById('disable-tables').checked, uploads: reducer.querySelectorAll('#archive-rows tr').length};
"""


def analysis(browser):
    wait_fold(browser)
    return browser.js("""
        return ['periodicity-gls', 'periodicity-window', 'periodicity-fold'].map(id => {
            const trace = document.getElementById(id).scientificPlot.traces[0];
            return [[...trace.x], [...trace.y]];
        });
    """)


def latency(browser):
    samples = browser.command("WebDriver:ExecuteAsyncScript", sandbox=None, args=[], script="""
        const done = arguments[arguments.length - 1], times = [];
        const node = document.querySelector('#dynamic-spectrum-chart');
        const url = document.querySelector('#viewer').dataset.datasetUrl;
        async function sample() {
            const start = performance.now();
            node.dispatchEvent(new KeyboardEvent('keydown', {key: times.length%2 ? 'ArrowDown' : 'ArrowUp',
                bubbles:true, cancelable:true}));
            const request = performance.now();
            const r = await fetch(url);
            await r.json();
            const response = performance.now();
            requestAnimationFrame(() => requestAnimationFrame(() => {
                times.push([performance.now()-start, response-request, r.status, node.scientificPlot.selection.channel]);
                if (times.length < 24) sample(); else done(times);
            }));
        }
        sample();
    """)["value"]
    assert all(x[2] == 200 for x in samples) and len({x[3] for x in samples}) == 2, samples[:3]
    print("24 moves + manifest, median/p95 ms [two frames, HTTP]", np.percentile(
        np.array(samples)[:, :2], [50, 95], axis=0).tolist(), flush=True)


def exercise(browser, url, root, state):
    key, size = prepare(browser, url)
    server = psutil.Process(pilot.running(state)["pid"])
    log = state / "refresh.log"

    def cycles():
        return [s for s in log.read_text().splitlines() if "Refresh complete trigger=automatic" in s]

    def worker():
        for child in server.children():
            try:
                if "rt4_online.pilot_refresh" in child.cmdline():
                    return child
            except psutil.NoSuchProcess:
                continue

    # Start just after an idle cycle, so the control measurement cannot overlap a worker.
    before = len(cycles())
    wait_for(lambda: len(cycles()) > before and not worker(), "No automatic refresh", timeout=40)
    print("Before", flush=True)
    latency(browser)
    assert not worker()
    saved = browser.js(SNAPSHOT)
    assert "Unsaved" in saved["flags"] and saved["scan"] == "LHC · Pair 2" and saved["order"] == "1"
    assert saved["uploads"] == 1 and len(saved["rms"]) == size - 1
    band = root / BAND
    added = band / "refresh-test.fits"
    assert band.resolve() == band and not added.exists() and not added.is_symlink()
    count = len(cycles())
    shutil.copyfile(next(band.glob("g24p461*.fits")), added)
    cpu = sum(server.cpu_times()[:2])
    start = monotonic()
    child = wait_for(worker, "No index worker", timeout=25)
    assert not any("server.lock" in f.path for f in child.open_files())
    print("During", flush=True)
    latency(browser)
    browser.click("#tab-light")
    select_trace(browser, 1)
    browser.click("#analyze-periodicity")
    browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled", "No search")
    browser.click("#periodicity-search [type=submit]")
    wait_fold(browser)

    curves = analysis(browser)
    assert child.is_running() and len(cycles()) == count
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    assert browser.js("return document.querySelector('#work-title').textContent") == "LHC · Pair 2"
    browser.click("#summary-tab")
    browser.until("return document.getElementById('work-title').textContent.includes('summary')", "No RAW stack")
    browser.click("#pairs-tab")
    browser.until("return document.getElementById('work-title').textContent === 'LHC · Pair 2'", "RAW state lost")
    browser.command("WebDriver:SwitchToParentFrame")
    wait_for(lambda: len(cycles()) >= count + 2, "Two refreshes did not finish", timeout=60)
    print(*cycles()[count:count+2], sep="\n", flush=True)
    assert '"added": 1' in cycles()[count] and '"published": false' in cycles()[count+1]
    browser.click('[href="#archive"]')
    browser.until(f"""
        const a = document.querySelector('#archive');
        return !a.inert && a.querySelector('#archive-search').value === 'g24p461' &&
            a.querySelector('[name=dataset_id]').value === '{key}' &&
            a.querySelector('#archive-bands [aria-selected=true]').dataset.band === 'M' &&
            a.querySelector('article:not([hidden])').textContent.includes('{size+1} indexed observation');
    """, "Updated catalogue / search / band missing")
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    assert analysis(browser) == curves
    browser.click("#close-periodicity")
    browser.click("#tab-dynamic")
    browser.until(PLOTS_READY, "No viewer")
    assert browser.js(SNAPSHOT) == saved
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Archive not ready")
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Reopen failed")
    switch_frame(browser, "viewer")
    changed(browser, size + 1)
    assert pilot.running(state)["pid"] == server.pid
    errors = re.findall(r"status=[45]\d\d", (state / "rt4fv.log").read_text())
    print("Server peak", next(s for s in Path(f"/proc/{server.pid}/status").read_text().splitlines()
                              if s.startswith("VmHWM")), "elapsed", monotonic()-start,
          "server CPU", sum(server.cpu_times()[:2])-cpu, "HTTP errors", errors, flush=True)
    assert not errors


@contextmanager
def browser_session(tmp, *, downloads=None):
    fx = free_port()
    profile = tmp / "profile"
    profile.mkdir()
    (profile / "user.js").write_text(f"""
user_pref("marionette.port", {fx});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
""")
    if downloads:
        with (profile / "user.js").open("a") as prefs:
            prefs.write(f"""
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/fits,application/zip");
""")
    firefox = ["firefox", "--headless", "--no-remote", "--profile", profile, "--marionette", "about:blank"]

    def connect():
        try:
            return socket.create_connection(("127.0.0.1", fx), timeout=1)
        except OSError:
            return None

    with process(firefox, tmp / "firefox.log", tmp):
        with wait_for(connect, "No Firefox", timeout=30) as channel:
            channel.settimeout(120)
            browser = Browser(channel)
            browser.command("WebDriver:SetWindowRect", width=1440, height=920)
            yield browser
            browser.command("WebDriver:DeleteSession")


def run(tmp, root, state, *, check=exercise, interval=INTERVAL, settings=""):
    port = free_port()
    script = shutil.copy(REPO / "start_archive.sh", tmp)
    (tmp / ".venv").symlink_to(sys.prefix)
    (tmp / "archive.conf").write_text(f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\n"
                                      f"RT4_ARCHIVE_PORT={port}\nRT4_ARCHIVE_REFRESH_INTERVAL={interval}\n"
                                      "RT4_ARCHIVE_ALLOW_FLAG_WRITES=1\n" + settings)
    env = {k: v for k, v in os.environ.items() if not k.startswith("RT4_ARCHIVE_")}
    env.update(http_proxy="http://127.0.0.1:1", https_proxy="http://127.0.0.1:1", no_proxy="127.0.0.1,localhost",
               XDG_CACHE_HOME=str(tmp / "cache"))
    subprocess.run([script], check=True, env=env)
    try:
        with browser_session(tmp) as browser:
            check(browser, f"http://127.0.0.1:{port}/", root, state)
    finally:
        subprocess.run([script, "stop"], check=True, env=env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work)
        run(tmp, shutil.copytree(args.archive, tmp / "copy", symlinks=True), tmp / "state")
