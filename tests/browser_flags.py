"""Offline integrated Firefox acceptance. The launcher can only write the temporary copy."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from browser_archive import OBSERVE, switch_frame
from browser_smoke import Browser, PLOTS_READY, SAMPLES, free_port, process, wait_for
from rt4_online.archive_live import refresh


def hashes(root):
    return {path: sha256(path.read_bytes()).digest() for path in root.rglob("*.fits")}


def open_viewer(browser, url):
    browser.command("WebDriver:Navigate", url=url)
    browser.click("#archive-form button[type=submit]")
    wait_for(lambda: browser.js("return location.hash === '#viewer'"), "Archive open failed", timeout=90)
    switch_frame(browser, "viewer")
    wait_for(lambda: browser.js(PLOTS_READY), "Plots did not load", timeout=60)


PLOT = """
const plot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
const ids = plot.data.observation_ids;
"""
STATE = PLOT + """
return {ids, column: plot.selection.column, pol: plot.data.polarization, range: plot.frame.range,
        velocity: performance.getEntriesByType('resource').map(e => new URL(e.name).searchParams.get('velocity')).filter(Boolean).at(-1),
        settings: ['mask-gaps', 'log-colors', 'color-palette'].map(id => {
            const field = document.getElementById(id);
            return field.type === 'checkbox' ? field.checked : field.value;
        })};
"""


def context(browser):
    x, y = browser.js(PLOT + """
        const r = plot.frame.node.getBoundingClientRect(), f = plot.frame.rect;
        return [r.left + (f.left+f.right)/2, r.top + (f.top+f.bottom)/2].map(Math.round);
    """)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y},
                     {"type": "pointerDown", "button": 2}, {"type": "pointerUp", "button": 2}])


def changed(browser, count):
    browser.until(f"""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        return p?.data?.observation_ids.length === {count} && p.frame.rect && p.selection &&
            document.getElementById('spectrum-chart').scientificPlot?.frame.rect &&
            document.getElementById('light-curve-chart').scientificPlot?.frame.rect;
    """, "Flagged revision did not render")


def exclude(browser):
    before = browser.js(STATE)
    context(browser)
    assert browser.js(STATE) == before
    browser.click("#flag-selected")
    changed(browser, len(before["ids"]) - 1)
    elapsed = browser.until("return window.flagElapsed", "Timing sample missing")
    after = browser.js(STATE)
    before["ids"].pop(before["column"])
    assert after["ids"] == before["ids"]
    assert after["column"] == min(before["column"], len(after["ids"]) - 1)
    assert after["pol"] == before["pol"] and after["settings"] == before["settings"]
    assert before["velocity"] and after["velocity"] == before["velocity"]
    return elapsed, after


def flags(browser, count):
    browser.click("#open-archive-flags")
    browser.until(f"return document.querySelectorAll('#archive-flags label').length === {count}", "Missing flags")


def verify(browser, url, root, index, band, total, log, large):
    path = band / "flagged_obs.dat"
    before = index.read_bytes(), path.read_bytes()
    open_viewer(browser, url)
    original = browser.js(STATE)
    size = len(original["ids"])
    assert size == total - 1
    loads = log.read_text().count("load_dataset")
    browser.js("""
        for (const id of ['flag-selected','persist-flags']) {
            document.getElementById(id).addEventListener('click', () => {
                const start = performance.now();
                const viewer = document.getElementById('viewer'), old = viewer.dataset.datasetUrl;
                window.flagElapsed = null;
                function sample() {
                    const ready = id === 'persist-flags' ? !document.getElementById('confirm-flags').open :
                        viewer.dataset.datasetUrl !== old && ['dynamic-spectrum-chart','spectrum-chart','light-curve-chart']
                        .every(name => document.getElementById(name).scientificPlot?.frame.rect);
                    if (ready) window.flagElapsed = performance.now() - start;
                    else requestAnimationFrame(sample);
                }
                requestAnimationFrame(sample);
            }, true);
        }
        for (const [id,value] of [['polarization','V'], ['color-palette','Thermal']]) {
            const control = document.getElementById(id);
            control.value = value;
            control.dispatchEvent(new Event('change'));
        }
    """)
    browser.until(PLOT + "return plot.data.polarization === 'V'", "Polarization did not change")
    browser.option("display-options", "#log-colors")
    browser.option("display-options", "#mask-gaps")
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    if not large:
        assert browser.js(PLOT + """
            const f = plot.frame.rect;
            return plot.hit({x: (f.left+f.right)/2, y: (f.top+f.bottom)/2}).column !== plot.selection.column;
        """)
        browser.click("#tab-diagnostics")
        browser.until("return !!document.querySelector('#diagnostic-rms-chart').scientificPlot", "No diagnostics")
        browser.click("#tab-dynamic")
        context(browser)
        browser.click("#dynamic-menu [data-add=spectrum]")
        browser.until("return document.querySelector('#spectrum-workspace-tools [data-count]').textContent === '1 curve'",
                      "Collected trace did not arrive")
    prior = browser.js(STATE)
    local, after = exclude(browser)
    assert "Unsaved changes" in browser.js("return document.getElementById('open-archive-flags').textContent")
    if large:
        assert prior["range"] == after["range"], (prior["range"], after["range"])
    else:
        assert browser.js("""
            return !document.querySelector('#diagnostic-rms-chart').scientificPlot &&
                document.querySelector('#spectrum-workspace-tools [data-count]').textContent === 'No curves added';
        """)
        assert after["range"]["y"] == prior["range"]["y"]
        # The two first active observations have the same timestamp and distinct IDs.
        assert browser.js(PLOT + "return plot.x[0] === plot.x[1]")
        exclude(browser)
        browser.choose_observation(size - 2)
        browser.until(PLOT + "return plot.selection.column === ids.length - 1 && !document.getElementById('open-properties').disabled",
                      "Last epoch did not load")
        exclude(browser)
        while len(browser.js(STATE)["ids"]) > 1:
            exclude(browser)
        context(browser)
        assert browser.js("return document.getElementById('flag-selected').disabled")
        browser.key("Escape")
    flags(browser, total)
    browser.click("#archive-flags [type=reset]")
    changed(browser, size)
    assert browser.js(STATE)["ids"] == original["ids"]
    assert "Unsaved" not in browser.js("return document.getElementById('open-archive-flags').textContent")
    flags(browser, total)
    browser.click("#archive-flags input:checked")
    browser.click("#archive-flags [type=submit]")
    changed(browser, total)
    times = [local]
    for _ in range(2):
        times.append(exclude(browser)[0])
    flags(browser, total)
    browser.click("#apply-flags")
    assert browser.js("""
        return document.getElementById('confirm-flags').open &&
            document.getElementById('flag-target').textContent.includes('M band') &&
            document.getElementById('flag-changes').textContent === '2 newly flagged · 1 restored · 2 total exclusions';
    """)
    browser.click("#cancel-flags")
    assert before == (index.read_bytes(), path.read_bytes())
    assert log.read_text().count("load_dataset") == loads
    flags(browser, total)
    browser.click("#apply-flags")
    browser.click("#persist-flags")
    browser.until("return !document.getElementById('confirm-flags').open", "Publication failed")
    elapsed = browser.until("return window.flagElapsed", "Timing sample missing")
    assert "Unsaved" not in browser.js("return document.getElementById('open-archive-flags').textContent")
    assert path.read_bytes() != before[1] and index.read_bytes() != before[0]
    assert log.read_text().count("load_dataset") == loads
    expected = browser.js(STATE)["ids"]
    assert len(expected) == total - 2
    print(f"{total} members, local click to three plots (ms) {times}, confirmed Apply (ms) {elapsed}", flush=True)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.command("WebDriver:DeleteAllCookies")
    open_viewer(browser, url)
    assert len(browser.js(STATE)["ids"]) == total - 2
    assert "Unsaved" not in browser.js("return document.getElementById('open-archive-flags').textContent")
    flags(browser, total)
    assert browser.js("return document.querySelectorAll('#archive-flags input:checked').length") == 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flag-write-cidrs", help="Exercise the optional direct CLI write restriction")
    parser.add_argument("--g107", type=Path, help="Read-only path to the archive's G107 m_band")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "archive"
        index = tmp / "index.zip"
        band = root / ("107.29+5.64" if args.g107 else "109.871+2.114") / "m_band"
        band.mkdir(parents=True)
        if args.g107:
            originals = hashes(args.g107)
            for path in [*originals, args.g107 / "flagged_obs.dat"]:
                dest = band / path.relative_to(args.g107)
                dest.parent.mkdir(parents=True, exist_ok=True)
                copyfile(path, dest)
        else:
            for i, sample in enumerate([SAMPLES[1], *SAMPLES]):
                copyfile(sample, band / f"sample-{i}.fits")
            (band / "flagged_obs.dat").write_text("sample-5.fits\n")
        pristine = hashes(root)
        refresh(root, index)
        with ZipFile(index) as zipped:
            listing = json.loads(zipped.read("index.json"))["datasets"]
            key, = [k for k, item in listing.items() if item["object"] == ("g107p29" if args.g107 else "cepa")]
        port, fx = free_port(), free_port()
        url = f"http://127.0.0.1:{port}/"
        log = tmp / "events.log"
        command = [sys.executable, "-c", OBSERVE, log, Path(sys.executable).with_name("rt4fv"),
                   "--no-browser", "--integrated", "--port", str(port), "--archive-root", root,
                   "--archive-index", index, "--archive-enable", key, "--allow-flag-writes"]
        if args.flag_write_cidrs is not None:
            command.extend(["--flag-write-cidrs", args.flag_write_cidrs])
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
        firefox = ["firefox", "--headless", "--no-remote", "--profile", profile, "--marionette", "about:blank"]

        def connect():
            try:
                with urlopen(url + "static/scripts/viewer.js", timeout=1):
                    return socket.create_connection(("127.0.0.1", fx), timeout=1)
            except OSError:
                return None

        with process(command, tmp / "server.log", tmp), process(firefox, tmp / "browser.log", tmp):
            with wait_for(connect, "Startup failed", timeout=30) as channel:
                channel.settimeout(120)
                browser = Browser(channel)
                browser.command("WebDriver:SetWindowRect", width=1440, height=920)
                verify(browser, url, root, index, band, listing[key]["observation_count"], log, bool(args.g107))
                browser.command("WebDriver:DeleteSession")
        published = [line for line in (tmp / "server.log").read_text().splitlines()
                     if "archive_flags_published" in line]
        assert len(published) == 1, published
        assert published[0].endswith(f"Z INFO operation=archive_flags_published client_ip=127.0.0.1 "
                                     f"dataset_id={key} band=M added=2 restored=1 total=2"), published
        assert pristine == hashes(root)
        if args.g107:
            assert originals == hashes(args.g107)
        print("PASS. Fresh browser session reopened saved exclusions. FITS hashes unchanged.")


if __name__ == "__main__":
    main()
