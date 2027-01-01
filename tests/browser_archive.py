"""Exercise the approved catalogue in Firefox and compare G107 live RT4B data to disk."""

import argparse
import re
import json
from pathlib import Path
from shutil import copyfile
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np
from werkzeug.wrappers import Response

from rt4_online.datasets import load_dataset
from browser_smoke import Browser, PLOTS_READY, SAMPLES, free_port, process, wait_for
from browser_ssddr_review import observe_review_plots
from science_response import decode


def compare_session(browser, url, rows, root):
    cookies = browser.command("WebDriver:GetCookies")
    session = next(item for item in cookies if item["name"] in ("session", "rt4_integrated_viewer"))

    def get(path):
        with urlopen(Request(url + path, headers={"Cookie": session["name"] + "=" + session["value"]}), timeout=45) as response:
            return Response(response.read(), status=response.status, headers=list(response.headers.items()))

    manifest = get(browser.js("return document.getElementById('viewer').dataset.datasetUrl")).json
    observations = manifest["observations"]
    assert len(observations) == len(rows)
    ids = [row["id"] for row in observations]
    assert len(set(ids)) == len(rows)
    paths = [root / row["path"] for row in rows]
    direct = load_dataset(paths)
    times = [s.mjd for s in direct._spectra]
    assert [r["filename"] for r in observations] == [p.name for p in paths]
    assert [r["mjd"] for r in observations] == times == [r["mjd_utc"] for r in rows]
    assert [r["utc"] for r in observations] == [s.isotime for s in direct._spectra]
    if len(rows) > 1:
        assert len(set(times)) == len(rows) - 1
    else:
        assert observations[0]["source"] == direct._spectra[0].sourcename
        print(f"Matched {observations[0]['source']} at UTC MJD {times[0]}", flush=True)
    for pol, field in (("I", "i_tab"), ("V", "v_tab"), ("LHC", "lhc_tab"), ("RHC", "rhc_tab")):
        data = decode(get(manifest["dynamic_url"] + "?layout=native&pol=" + pol))["data"]
        assert data["observation_ids"] == ids
        np.testing.assert_array_equal(data["mjd"], times)
        offset = 0
        for spectrum, count in zip(direct._spectra, data["channel_counts"], strict=True):
            section = slice(offset, offset + count)
            np.testing.assert_array_equal(data["velocity"][section], spectrum.velocity_table)
            np.testing.assert_array_equal(data["amplitude"][section], getattr(spectrum, field))
            offset += count
        assert offset == len(data["amplitude"]) == len(data["velocity"])
        print(f"{pol}: {offset:,} native velocities and samples agree exactly", flush=True)


def viewport(browser):
    return browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.frame.range.x")


# Run the real CLI with a test-only record of file opens and revision changes.
OBSERVE = """
import runpy
import sys
from rt4_online import ssddr
from rt4_online.workspaces import Workspaces
from rt4_online.main import routes

# Exercise the real reducer offline, with its own disposable state.
from pathlib import Path
scratch = Path(sys.argv[1]).parent
factory = ssddr.create_app
def offline(*, config, **kwargs):
    return factory(config={**config, "SSDDR_CALIBRATION_REFRESH": False,
                           "SSDDR_CALIBRATION_CACHE_DIR": scratch / "tables",
                           "SSDDR_WORKSPACE_DIR": scratch / "workspaces"}, **kwargs)
ssddr.create_app = offline

log = open(sys.argv[1], "w", buffering=1)
del sys.argv[:2]

def observe(event, args):
    if event == "open" and isinstance(args[0], str) and args[0].endswith((".fits", "flagged_obs.dat")):
        print(args[0], file=log)

sys.addaudithook(observe)
load = routes.load_dataset
def track_load(*args, **kwargs):
    print("load_dataset", file=log)
    return load(*args, **kwargs)
routes.load_dataset = track_load

replace = Workspaces.replace
def track(*args, **kwargs):
    revision = replace(*args, **kwargs)
    print("revision", revision.revision if revision else "-", file=log)
    return revision
Workspaces.replace = track
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def laptop(browser):
    browser.command("WebDriver:SetWindowRect", width=1366, height=768)
    x, y = browser.js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
    browser.command("WebDriver:SetWindowRect", width=1366 + x, height=768 + y)
    browser.until("return innerWidth === 1366 && innerHeight === 768", "Unexpected viewport")


def capture(browser, directory, name):
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
        browser.js("window.painted=false; requestAnimationFrame(()=>requestAnimationFrame(()=>window.painted=true))")
        browser.until("return window.painted", "Waiting for paint")
        browser.screenshot(directory / (name + ".png"))


def choose_archive(browser):
    browser.click("#open-archive")
    browser.until("return location.pathname === '/archive' && !!document.querySelector('#archive:not([hidden])')",
                  "Archive page did not appear")
    assert not browser.js("return !!document.querySelector('#archive-dialog')")
    assert browser.js("return document.querySelector('#archive-form button').textContent") == "Open in RT4SV++ Online"


def check_summary(browser, entry):
    rows = entry["observations"]
    assert browser.js("return document.querySelector('#archive-form').elements.dataset_id.value") == entry["dataset_id"]
    text = browser.js("return document.querySelector('.archive-detail').innerText")
    assert entry["object"] in text and entry["transition"] in text
    assert f'{len(rows):,} manifest observations' in text and "before flag filtering" in text
    assert rows[0]["header"]["DATE-OBS"] in text and "Records differ" in text
    assert "6668518000 Hz" in text and "6668518070 Hz" in text
    assert browser.js("""
        return [...document.querySelectorAll('#archive article:not([hidden]) tbody tr')]
            .map(row => [...row.cells].map(cell => cell.textContent));
    """) == [[r["header"]["DATE-OBS"], Path(r["path"]).name] for r in reversed(rows[-5:])]
    assert all(r["header"][k] in text for r in rows for k in ("SRC_RA", "SRC_DEC"))
    assert "m_band/" not in text


def browse(browser, entry, cep, log, screenshots=None):
    current = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    before = log.read_text()
    choose_archive(browser)
    assert browser.js("return document.querySelectorAll('#archive input[type=radio]').length") == (2 if cep else 1)
    assert "xcepa" not in browser.js("return document.querySelector('#archive').textContent")
    browser.click(f'#archive label:has([data-id="{entry["dataset_id"]}"]) input')
    check_summary(browser, entry)
    if screenshots:
        browser.screenshot(screenshots / "archive-wide.png")
    if cep:
        browser.click(f'#archive label:has([data-id="{cep["dataset_id"]}"]) input')
        check_summary(browser, cep)
        browser.key("\ue007")  # Enter on a radio must not open the snapshot.
        browser.key("Up")
        check_summary(browser, entry)
        browser.command("WebDriver:SetWindowRect", width=390, height=800)
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive-search"), text="cepa")
        check_summary(browser, cep)
        assert browser.js("return document.documentElement.scrollWidth <= innerWidth")
        if screenshots:
            browser.screenshot(screenshots / "archive-narrow.png")
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive-search"), text="xxx")
        assert browser.js("return !document.querySelector('#archive-empty').hidden && document.querySelector('#archive-form button').disabled")
        browser.js("const q=document.querySelector('#archive-search'); q.value=''; q.dispatchEvent(new Event('input'))")
        browser.command("WebDriver:SetWindowRect", width=1440, height=920)
        if current:
            browser.click(f'#archive label:has([data-id="{cep["dataset_id"]}"]) input')
            check_summary(browser, cep)
        else:
            check_summary(browser, entry)
    assert browser.js("return document.querySelector('#archive-form [name=revision]').value") == current.rsplit("/", 1)[-1]
    assert log.read_text() == before
    print("Catalogue browsing: zero FITS opens, zero sidecar opens and zero revision changes.", flush=True)


def open_selected(browser, entry, log, *, integrated=False):
    before = log.read_text()
    browser.js("""
        const posts = [];
        const original = window.originalFetch ??= window.fetch;
        window.fetch = (url, options) => {
            if (options?.method === 'POST') {
                posts.push([new URL(url).pathname, options.body instanceof URLSearchParams,
                            [...options.body.keys()].sort(), options.body.get('dataset_id')]);
                sessionStorage.setItem('archive-posts', JSON.stringify(posts));
            }
            return original(url, options);
        };
        const send = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function(body) {
            sessionStorage.setItem('archive-xhr', 'sent');
            return send.call(this, body);
        };
    """)
    browser.click("#archive-form button[type=submit]")
    if integrated:
        browser.until("return location.hash === '#viewer'", "The viewer tab did not open")
        switch_frame(browser, "viewer")
    wait_for(lambda: browser.js("if (!['/', '/viewer'].includes(location.pathname)) return false;" + PLOTS_READY),
             "Archive dataset did not render", timeout=90)
    assert browser.js("return JSON.parse(sessionStorage.getItem('archive-posts'))") == [
        ["/archive/open", True, ["csrf", "dataset_id", "revision"], entry["dataset_id"]]]
    assert not browser.js("return sessionStorage.getItem('archive-xhr')")
    events = log.read_text()[len(before):].splitlines()
    assert events.count("load_dataset") == 1
    assert events.count("flagged_obs.dat") == int("flag_file" in entry)
    assert [e for e in events if "/" not in e and e.endswith(".fits")] == [
        Path(r["path"]).name for r in entry["observations"]]
    revision = browser.js("return document.querySelector('#viewer').dataset.datasetUrl.split('/').pop()")
    assert [e for e in events if e.startswith("revision ")] == ["revision " + revision]
    print(f'{entry["object"]} opened with one form-encoded POST and no FITS upload.', flush=True)


def failed_replacement(browser):
    browser.until(PLOTS_READY, "Seed dataset did not render")
    browser.choose_observation(2)
    browser.until(f"return document.querySelector('#active-filename-badge').textContent === '{SAMPLES[1].name}'",
                  "Selection did not change")
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    zoomed = viewport(browser)
    current = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    choose_archive(browser)
    browser.click("#archive-form button[type=submit]")
    browser.until("return document.querySelector('#archive-status').textContent.includes('missing')",
                  "Missing archive member was not reported")
    assert browser.js("return location.pathname === '/archive' && !document.querySelector('.archive-detail').hidden")
    browser.click("#return-viewer")
    browser.until("return location.pathname === '/' && !document.querySelector('#viewer').hidden", "Did not return")
    assert browser.js("return document.querySelector('#viewer').dataset.datasetUrl") == current
    assert browser.js("return document.querySelector('#active-filename-badge').textContent") == SAMPLES[1].name
    assert viewport(browser) == zoomed
    print("A missing archive member left the zoom, selection and revision intact.", flush=True)


def archive(browser, url, args, log):
    entries = json.loads(args.manifest.read_text())["datasets"]
    entry, = [d for d in entries if (d["object"], d["transition"]) == ("g107p29", "CH3OH 6668")]
    rows = entry["observations"]
    assert len(rows) == 3339
    if "flag_file" in entry:
        assert entry["flag_file"]["path"] == "107.29+5.64/m_band/flagged_obs.dat"
        rows = [r for r in rows if Path(r["path"]).name != "g107p29_59967885.fits"]
        assert len(rows) == 3338
    if args.desktop_filenames:
        assert [Path(r["path"]).name for r in rows] == args.desktop_filenames.read_text().splitlines()
    approved = {a["dataset_id"] for a in json.loads(args.approvals.read_text())["approvals"]}
    cep = next((d for d in entries if d["object"] == "cepa" and d["dataset_id"] in approved), None)
    browse(browser, entry, cep, log, args.screenshots)
    unapproved = next(d["dataset_id"] for d in entries if d["object"] == "xcepa")
    assert unapproved not in approved
    before = log.read_text()
    browser.js("""
        const form = document.querySelector('#archive-form');
        const body = new URLSearchParams(new FormData(form));
        body.set('dataset_id', arguments[0]);
        fetch(form.action, {method: "POST", body}).then(r => window.unapprovedStatus = r.status);
    """, unapproved)
    browser.until("return window.unapprovedStatus === 404", "Unapproved xcepa was not rejected")
    assert log.read_text() == before
    open_selected(browser, entry, log)
    assert browser.js("return document.querySelector('#observation-options').length") == len(rows)

    initial = viewport(browser)
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    zoomed = viewport(browser)
    assert initial[0] < zoomed[0] < zoomed[1] < initial[1]
    browser.click("#reset-zoom")
    assert viewport(browser) == initial
    for index in (3047, 3048, len(rows) - 1):
        browser.choose_observation(index + 1)
        name = Path(rows[index]["path"]).name
        browser.until(f"return document.querySelector('#active-filename-badge').textContent === {json.dumps(name)}",
                      "Selection did not reach " + name)
    print("Zoom, reset, both equal epochs and the final observation passed.", flush=True)
    compare_session(browser, url, rows, args.root)
    if "flag_file" in entry:
        browser.click("#open-archive-flags")
        browser.until("return document.querySelectorAll('#archive-flags label').length === 3339",
                      "Missing restore options")
        assert "g107p29_59967885.fits" in browser.js(
            "return document.querySelector('#archive-flags input:checked').parentNode.textContent")
        browser.click("#archive-flags input:checked")
        browser.click("#archive-flags button[type=submit]")
        browser.until("return document.querySelector('#observation-options')?.length === 3339",
                      "Unflagging did not restore the observation")
        browser.until(PLOTS_READY, "Restored observations did not render")
        browser.click("#open-archive-flags")
        browser.until("return !!document.querySelector('#archive-flags label')", "Flag list did not reopen")
        browser.click("#archive-flags label input")
        browser.click("#archive-flags button[type=submit]")
        browser.until("return document.querySelector('#observation-options')?.length === 3338",
                      "New exclusion did not take effect")
        browser.until(PLOTS_READY, "Edited observations did not render")
        compare_session(browser, url, entry["observations"][1:], args.root)
        print("Restoring the archived observation and excluding the first observation passed.", flush=True)

    if cep:
        browse(browser, entry, cep, log)
        open_selected(browser, cep, log)
        check_archived_flags(browser, cep, args.root)


def check_archived_flags(browser, entry, root):
    browser.click("#open-archive-flags")
    count = entry["observation_count"]
    browser.until(f"return document.querySelectorAll('#archive-flags label').length === {count}",
                  "Missing observation flags")
    names = (root / entry["flag_file"]["path"]).read_text().splitlines() if "flag_file" in entry else []
    expected = [Path(row["path"]).name for row in entry["observations"] if Path(row["path"]).name in names]
    assert browser.js("""
        return [...document.querySelectorAll('#archive-flags input:checked')]
            .map(item => item.parentNode.textContent.split(' · ')[1]);
    """) == expected
    assert browser.js("return document.querySelector('#observation-options').length") == count - len(expected)
    browser.click("#archive-flags button[type=button]")
    print(f'{entry["object"]} opened with {len(expected)} archived exclusions and {count - len(expected)} active.',
          flush=True)


def live_archive(browser, band, index, refresh_command, log):
    def entry():
        with ZipFile(index) as generation:
            key, = json.loads(generation.read("index.json"))["datasets"]
            return json.loads(generation.read(f"datasets/{key}.json"))

    choose_archive(browser)
    assert "3 indexed observations" in browser.js("return document.querySelector('#archive').innerText")
    open_selected(browser, entry(), log)
    assert browser.js("return document.querySelector('#observation-options').length") == 2
    old = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    before = log.read_text()
    choose_archive(browser)
    browser.click("#return-viewer")
    browser.until("return !document.querySelector('#viewer').hidden", "Viewer did not resume")

    nested = band / "run" / "new"
    nested.mkdir(parents=True)
    copyfile(SAMPLES[-1], band / "direct.fits")
    copyfile(SAMPLES[-1], nested / "nested.fits")
    (nested / "broken.fits").write_bytes(b"malformed")
    result = json.loads(subprocess.check_output(refresh_command))
    assert (result["scanned"], result["reused"], result["review_files"]) == (3, 3, 1)
    choose_archive(browser)
    page = browser.js("return document.querySelector('#archive').innerText")
    assert "5 indexed observations" in page and "broken.fits" not in page
    assert browser.js("return [...document.querySelectorAll('#archive tbody td:last-child')].slice(0,2).map(c=>c.textContent)") == [
        "nested.fits", "direct.fits"]
    assert log.read_text() == before
    assert browser.js("return document.querySelector('#viewer').dataset.datasetUrl") == old
    assert browser.js("return document.querySelector('#observation-options').length") == 2
    open_selected(browser, entry(), log)
    assert browser.js("return document.querySelector('#observation-options').length") == 4
    current = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    assert current != old
    browser.click("#open-archive-flags")
    browser.until("return document.querySelectorAll('#archive-flags label').length === 5", "Missing live flags")
    assert "a.fits" in browser.js("return document.querySelector('#archive-flags input:checked').parentNode.textContent")
    browser.click("#archive-flags button[type=button]")

    good = index.read_bytes()
    failed = subprocess.run([*refresh_command, "--root", str(band / "missing")], capture_output=True)
    assert failed.returncode and index.read_bytes() == good
    choose_archive(browser)
    (nested / "nested.fits").write_bytes(b"changed")
    browser.click("#archive-form button")
    browser.until("return document.querySelector('#archive-status').textContent.includes('changed')", "No integrity error")
    browser.click("#return-viewer")
    browser.until("return !document.querySelector('#viewer').hidden", "Could not return from failed open")
    assert browser.js("return document.querySelector('#viewer').dataset.datasetUrl") == current
    assert browser.js("return document.querySelector('#observation-options').length") == 4
    print("Live refresh, nested discovery, archived flags, failed refresh and failed open passed.", flush=True)


def switch_frame(browser, name):
    browser.until(f"""
        const frame = document.querySelector('#{name}-frame');
        return !frame.inert && frame.contentDocument?.readyState === 'complete' &&
               frame.contentDocument.URL === frame.src;
    """, f"{name} frame did not load")
    browser.command("WebDriver:SwitchToFrame", element=browser.element(f"#{name}-frame"))


def reduce_pair(browser, raw):
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(raw.absolute()))
    browser.until("return !document.querySelector('#open-archive').disabled", "RAW archive did not stage")
    browser.click("#disable-tables")
    browser.click("#open-archive")
    wait_for(lambda: browser.js("""
        return document.querySelector('#work-title').textContent === 'LHC · Pair 1' &&
            document.querySelector('#scan-plots').getAttribute('aria-busy') === 'false';
    """), "First scan did not open", timeout=60)
    browser.click("#accept")
    browser.until("return document.querySelector('#stack-order').textContent === '1' && " +
                  "document.querySelector('#work-title').textContent === 'LHC · Pair 2'", "Pair did not advance")


def finish_reduction(browser, raw):
    reduce_pair(browser, raw)
    for pol in ("LHC", "RHC"):
        assert browser.js("return !document.querySelector('#open-viewer:not([hidden])')")
        if pol == "RHC":
            browser.until("return document.querySelector('#work-title').textContent === 'RHC · Pair 1' && " +
                          "!document.querySelector('#accept').disabled", "Missing RHC scan")
            browser.click("#accept")
        browser.until("return !document.querySelector('#summary-tab').disabled", "No stack to summarize")
        browser.click("#summary-tab")
        browser.until(f"return document.querySelector('#work-title').textContent === '{pol} · Stack summary' && " +
                      "!document.querySelector('#confirm').disabled", "Could not confirm stack")
        browser.click("#confirm")
    browser.until("return !document.querySelector('#export-view').hidden && !document.querySelector('#download').disabled",
                  "Final spectra are unavailable")


def download_result(browser, downloads):
    browser.click("#download")
    def downloaded():
        files = list(downloads.glob("*.fits"))
        if files and files[0].stat().st_size and not list(downloads.glob("*.part")):
            return files[0]
    return wait_for(downloaded, "Firefox did not download the FITS", timeout=35)


def handoff(browser, url, raw, directory, index, downloads, log):
    catalogue = "return [...document.querySelectorAll('#archive [data-id]')].map(e => e.dataset.id)"
    before, ids = index.read_bytes(), browser.js(catalogue)
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Archive open failed")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Initial viewer failed")
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    zoom = viewport(browser)
    dataset = "return document.querySelector('#viewer').dataset.datasetUrl"
    previous = browser.js(dataset)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    finish_reduction(browser, raw)
    browser.until("return !document.querySelector('#open-viewer').hidden", "No finalized FITS")
    assert browser.js("return document.querySelector('#open-viewer').textContent") == "Open in RT4SV++ Online"
    stored, = (directory / "workspaces").glob("*/review-*/result.fits")
    fingerprint = stored.stat(), stored.read_bytes()
    marker = log.read_text()
    browser.js("""
        const send = window.fetch;
        window.handoffs = [];
        window.fetch = (url, options) => {
            if (handoffs.length === 0) options.body.set('revision', 'stale');
            handoffs.push([new URL(url).pathname, options.method, options.body instanceof URLSearchParams,
                           Object.fromEntries(options.body)]);
            if (handoffs.length === 2) window.fetch = send;
            return send(url, options);
        };
        const upload = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function(body) { handoffs.push('xhr'); return upload.call(this, body); };
    """)
    browser.click("#open-viewer")
    browser.until("return document.querySelector('#status').textContent.includes('workspace changed')",
                  "Stale request did not report an error")
    assert browser.js("return parent.location.hash") == "#ssddr" and log.read_text() == marker
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    assert browser.js(dataset) == previous and viewport(browser) == zoom
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    browser.click("#open-viewer")
    browser.until("return parent.location.hash === '#viewer'", "Handoff failed")
    failed, success = browser.js("return handoffs")
    path, method, encoded, body = success
    assert path == failed[0] and path.endswith("/viewer") and method == "POST" and encoded
    assert sorted(body) == ["csrf", "product", "reduction_revision", "revision"]
    assert body["revision"] == previous.split("/")[-1] and body["product"] == failed[3]["product"]
    browser.command("WebDriver:SwitchToParentFrame")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Result did not render")
    current = browser.js(dataset)
    assert current != previous and not list(downloads.iterdir())
    assert log.read_text()[len(marker):].splitlines().count("load_dataset") == 1
    assert stored.stat().st_ino == fingerprint[0].st_ino and stored.stat().st_mtime_ns == fingerprint[0].st_mtime_ns
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    assert browser.js("return !document.querySelector('#export-view').hidden && !document.querySelector('#open-viewer').hidden")
    product = download_result(browser, downloads)
    assert product.read_bytes() == fingerprint[1]
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    mjd = load_dataset([product])._spectra[0].mjd
    compare_session(browser, url, [dict(path=product.name, mjd_utc=mjd)], downloads)
    product.rename(directory / "integrated.fits")
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#catalogue-view').inert && !document.querySelector('#archive').inert",
                  "Archive did not reload")
    assert browser.js(catalogue) == ids and index.read_bytes() == before
    # Fresh signed sessions, including valid CSRF credentials for the second browser identity.
    # Delete from the reducer path so its path-scoped cookie is included.
    browser.command("WebDriver:Navigate", url=url + "/ssddr/")
    previous_owner = browser.js("return document.querySelector('#archive-form').dataset.csrf")
    browser.command("WebDriver:DeleteAllCookies")
    browser.command("WebDriver:Navigate", url=url)
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    assert previous_owner != browser.js("return document.querySelector('#archive-form').dataset.csrf")
    assert body["csrf"] != browser.js("return frameElement.viewerCredentials().csrf")
    browser.js("""
        const [path, body, current] = arguments;
        const headers = {'X-CSRF-Token': document.querySelector('#archive-form').dataset.csrf};
        Object.assign(body, frameElement.viewerCredentials());
        Promise.all([fetch(path, {method: 'POST', headers, body: new URLSearchParams(body)}), fetch(current)])
            .then(results => window.denied = results.map(r => r.status));
    """, path, body, current)
    browser.until("return !!window.denied", "Second session check did not finish")
    denied = browser.js("return denied")
    assert denied == [404, 404], denied
    browser.command("WebDriver:SwitchToParentFrame")
    print("SSDDR handoff, stale and independent sessions, stored bytes and unchanged archive passed.", flush=True)


def check_header(browser, title=None):
    assert browser.js("""
        const [title] = arguments;
        const bar = document.querySelector('body > header.app-header');
        return document.querySelectorAll('body > header').length === 1 &&
            document.querySelectorAll('#theme-select').length === 1 &&
            bar.querySelector('.institution img').naturalWidth > 0 &&
            bar.querySelector('.institution').textContent.includes('NCU') &&
            bar.querySelector('#theme-select').value === document.documentElement.dataset.theme &&
            [...bar.querySelectorAll('img')].every(img => img.naturalWidth && img.clientWidth) &&
            (title ? bar.querySelector('.app-name').textContent === title && !!bar.querySelector('.app-name img')
                   : bar.querySelectorAll('#applications a > :is(img,svg)').length === 4) &&
            [...document.querySelectorAll('iframe[src]')].every(frame =>
                !frame.contentDocument.querySelector('body > header, #theme-select, .brand, .affiliation, [data-theme-choice]'));
    """, title)


def zoom_reducer(browser):
    browser.until("""
        return document.querySelector('#scan-plots').getAttribute('aria-busy') === 'false' &&
            document.querySelector('#primary').width > 0;
    """, "Scan not ready for zoom")
    observe_review_plots(browser)
    browser.js("""
        const canvas = document.querySelector('#primary');
        const rect = canvas.getBoundingClientRect();
        canvas.dispatchEvent(new WheelEvent('wheel', {deltaY: -120, cancelable: true,
            clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2}));
    """)
    browser.until("return reviewPlots.primary.vertical.size && !reviewPlots.primary.frame", "Reducer did not zoom")


def theme_with_both_tools(browser):
    check_header(browser)
    browser.js("""
        window.mounted = [...document.querySelectorAll('iframe')].map(frame => frame.contentDocument);
        const plot = mounted[1].defaultView.reviewPlots.primary;
        window.beforeTheme = {pixels: plot.canvas.toDataURL(), x: plot.range(), y: plot.yView};
    """)
    browser.theme("dark")
    browser.until("""
        const plot = mounted[1].defaultView.reviewPlots.primary;
        return plot.canvas.toDataURL() !== beforeTheme.pixels &&
            mounted.every(doc => doc.documentElement.dataset.theme === 'dark') &&
            getComputedStyle(document.querySelector('.app-header')).backgroundColor === 'rgb(37, 37, 37)' &&
            getComputedStyle(document.querySelector('.archive-list')).backgroundColor === 'rgb(28, 28, 28)';
    """, "The reducer, header or Archive did not change palette")
    browser.click('[href="#viewer"]')
    browser.until("""
        return mounted[0].querySelector('#spectrum-chart').scientificPlot.frame.colors.surface === '#1c1c1c';
    """, "Viewer did not redraw in dark mode")
    browser.theme("light")
    browser.click('[href="#ssddr"]')
    browser.until("""
        const plot = mounted[1].defaultView.reviewPlots.primary;
        return mounted.every((doc, i) => doc === document.querySelectorAll('iframe')[i].contentDocument &&
            doc.documentElement.dataset.theme === 'light') &&
            JSON.stringify([plot.range(), plot.yView]) === JSON.stringify([beforeTheme.x, beforeTheme.y]) &&
            mounted[1].querySelector('#stack-order').textContent === '1' &&
            mounted[1].querySelector('#work-title').textContent === 'LHC · Pair 2' &&
            plot.canvas.toDataURL() === beforeTheme.pixels;
    """, "Theme switch lost a mounted tool, reducer decision, scan, zoom or plot palette")
    print("Both mounted tools repainted in place and retained reduction state and zoom.", flush=True)


def all_live_datasets(browser, args, log):
    def search(term):
        browser.js("""
            const search = document.querySelector('#archive-search');
            search.value = arguments[0];
            search.dispatchEvent(new Event('input'));
        """, term)

    def choose_alias(label):
        browser.click("#object-filter summary")
        browser.click("#alias-clear")
        assert browser.js("return document.querySelector('#archive-form button').disabled")
        browser.click(f'#archive-aliases input[value="{keys[label]}"]')
        browser.click("#object-filter summary")
        assert summary()[3:] == [label, keys[label]]

    def summary():
        return browser.js("""
            const id = document.querySelector('#archive-form').elements.dataset_id.value;
            const [article] = document.querySelectorAll('#archive article:not([hidden])');
            if (article.id === 'archive-union') {
                const selected = [...document.querySelectorAll('#archive-aliases input:checked')];
                if (selected.length < 2 || selected[0].value !== id) throw new Error('Invalid combined selection');
            } else if (article.dataset.summary !== id) throw new Error('Selection differs from summary');
            return [document.querySelector('#archive-directory').textContent,
                    [...document.querySelectorAll('#archive-bands button')].map(b => b.textContent).join(''),
                    document.querySelector('#archive-bands [aria-selected=true]').textContent,
                    document.querySelector('.archive-detail h2').textContent, id];
        """)

    check_header(browser)
    browser.theme("light")
    browser.command("WebDriver:Refresh")
    check_header(browser)
    assert browser.js("return document.documentElement.dataset.theme === 'light'")
    browser.command("WebDriver:SetWindowRect", width=390, height=800)
    assert browser.js("return document.querySelector('.app-header').scrollWidth <= innerWidth")
    browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    assert browser.js("""
        return location.pathname === '/' && !location.hash &&
            document.querySelector('#applications [aria-current]').textContent === 'Archive' &&
            [...document.querySelectorAll('#applications a')].map(a => a.textContent).join('|') ===
                'Archive|RT4SV++ Online|SSDDR Online|Tools' &&
            [...document.querySelectorAll('iframe')].every(frame => !frame.src);
    """)
    with ZipFile(args.live_index) as generation:
        listing = json.loads(generation.read("index.json"))["datasets"]
        keys = {row["object"]: key for key, row in listing.items()}
        assert sorted(browser.js("return [...document.querySelectorAll('[data-id]')].map(r=>r.dataset.id)")) == sorted(listing)
        sources = browser.js("return [...document.querySelectorAll('[data-directory]')].map(r=>r.dataset.directory)")

        def coordinates(directory):
            longitude, latitude = re.fullmatch(r"[gG]?([0-9.]+)([+-][0-9.]+)", directory).groups()
            return float(longitude), float(latitude), directory

        assert sources == sorted(set(sources), key=coordinates)
        print(f"{len(listing)} datasets, {len(sources)} numerically ordered source directories.", flush=True)
        for label in ("109.871+2.114", "G109.871+2.114", "g109.871+2.114"):
            search(label)
            assert summary()[:2] == ["109.871+2.114", "MX"]
            assert browser.js("return document.querySelectorAll('#archive fieldset label:not([hidden])').length") == 1
        search("ch3oh 12178")
        assert summary()[2] == "X"
        assert browser.js("""
            return [...document.querySelectorAll('#archive fieldset label')].every(row =>
                row.hidden !== row.textContent.includes('CH3OH 12178'));
        """)
        search("S252")
        assert summary()[:4] == ["188.946+0.886", "MX", "M", "s252"]
        browser.click("#band-X")
        assert summary()[2:4] == ["X", "s252"]
        entry = json.loads(generation.read(f"datasets/{summary()[4]}.json"))
        mismatch = any(r["header"]["MOLECULE"] != entry["transition"] for r in entry["observations"])
        assert mismatch == ("Historical MOLECULE" in browser.js(
            "return document.querySelector('#archive article:not([hidden])').innerText"))
        search("27.365-0.166")
        assert browser.js("return document.querySelector('#archive-dataset').parentNode.hidden")
        assert browser.js("return !document.querySelector('#archive-union').hidden")
        choose_alias("g27p36")
        choose_alias("g27p365")
        search("G27P36")
        assert browser.js("return document.querySelectorAll('#archive-aliases :checked').length") == 2
        assert browser.js("return !document.querySelector('#archive-union').hidden")
        search("XCePa")
        assert summary() == ["109.871+2.114", "MX", "X", "xcepa", keys["xcepa"]]
        browser.click("#band-M")
        if "cepa_l" in keys:
            assert browser.js("return !document.querySelector('#archive-union').hidden")
            assert "Filename labels differing from OBJECT" in browser.js(
                "return document.querySelector('#archive-union').innerText")
        else:
            assert summary()[2:] == ["M", "cepa", keys["cepa"]]
        browser.key("Right")
        assert summary()[2] == "X"
        if args.screenshots:
            browser.screenshot(args.screenshots / "integrated.png")
        assert not log.read_text()
        print("Coordinate label, name, transition, multi-dataset selection and band checks passed without reads.", flush=True)
        recovered = [label for label in ("cepa_l", "g111p24") if label in keys]
        for label in ("xcepa", "cepa", *recovered, "g27p365", "g27p36", "g107p29"):
            before = log.read_text()
            if label == "cepa":
                browser.click("#band-M")
                if "cepa_l" in keys:
                    choose_alias("cepa")
            else:
                search(label)
                if browser.js("return !document.querySelector('#archive-union').hidden"):
                    choose_alias(label)
            assert summary()[3:] == [label, keys[label]]
            assert log.read_text() == before
            entry = json.loads(generation.read(f"datasets/{keys[label]}.json"))
            mixed = label == "xcepa"
            open_selected(browser, entry, log, integrated=True)
            check_archived_flags(browser, entry, args.live_root or args.root)
            if mixed:
                assert browser.js("return document.querySelector('#mixed-rest').innerText.includes('Δ270 Hz')")
                assert browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.rows.length") == (
                    entry["observation_count"] - listing[keys[label]]["excluded_count"])
                browser.click("#open-velocity-integral")
                browser.js("""
                    const f = document.getElementById("velocity-average-form");
                    f.elements.lower.value = -8;
                    f.elements.upper.value = 3;
                    for (const q of f.elements.quantity) q.checked = true;
                    f.requestSubmit();
                """)
                browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '4 curves'",
                              "Mixed X integral and profile curves did not arrive")
                browser.click("#open-archive-flags")
                browser.until("return document.querySelectorAll('#archive-flags label').length > 0", "Missing flags")
                browser.js("""
                    for (const label of document.querySelectorAll('#archive-flags label')) {
                        const box = label.querySelector('input');
                        if (!box.checked && label.textContent.includes('12178595000 Hz')) box.click();
                    }
                """)
                browser.click("#archive-flags button[type=submit]")
                browser.until("return document.querySelector('#mixed-rest').hidden", "REST notice did not clear")
                browser.until(PLOTS_READY, "Historical X-band subset did not render")
                assert browser.js("return document.querySelector('#observation-options').length") == 133
                browser.click("#open-properties")
                text = browser.js("return document.querySelector('#header-table-container').innerText")
                original = entry["observations"][0]["header"]["MOLECULE"]
                for value in ("CH3OH 12178", original, "12178594730 Hz", "FITS rest frequency"):
                    assert value in text, value
                assert ("Historical MOLECULE declaration differs" in text) == (original != entry["transition"])
                browser.key("Escape")
            assert browser.js("return document.querySelector('#spectrum-chart').scientificPlot.frame.colors.surface === '#fff'")
            if label in recovered:
                browser.click("#open-properties")
                text = browser.js("return document.querySelector('#header-table-container').innerText")
                assert "Filename label disagrees with OBJECT" in text and label in text
                assert entry["observations"][0]["filename_label"] in text
                browser.key("Escape")
            browser.choose_observation(2)
            browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
            zoomed = viewport(browser)
            state = "return [document.querySelector('#viewer').dataset.datasetUrl, " + \
                    "document.querySelector('#active-filename-badge').textContent]"
            previous = browser.js(state)
            browser.command("WebDriver:SwitchToParentFrame")
            check_header(browser)
            browser.click('[href="#ssddr"]')
            switch_frame(browser, "ssddr")
            assert browser.js("return document.documentElement.dataset.theme === 'light'")
            assert browser.js("return !!document.querySelector('#archive-form [type=file]')")
            if args.raw:
                if label == "xcepa":
                    reduce_pair(browser, args.raw)
                    zoom_reducer(browser)
                assert browser.js("return document.querySelector('#stack-order').textContent === '1' && " +
                                  "document.querySelector('#work-title').textContent === 'LHC · Pair 2'")
            browser.command("WebDriver:SwitchToParentFrame")
            if label == "xcepa" and args.raw:
                theme_with_both_tools(browser)
            browser.click('[href="#viewer"]')
            switch_frame(browser, "viewer")
            assert browser.js(state) == previous and viewport(browser) == zoomed
            browser.command("WebDriver:SwitchToParentFrame")
            browser.click('[href="#archive"]')
            browser.until("return !document.querySelector('#catalogue-view').inert && " +
                          "!document.querySelector('#archive').inert && !document.querySelector('#archive-form button').disabled",
                          "Archive did not refresh")
            assert summary()[4] == keys[label]
            assert browser.js("return document.querySelector('#archive-form').elements.revision.value") == previous[0].split("/")[-1]
        browser.command("WebDriver:Refresh")
        check_header(browser)
        assert browser.js("return document.querySelector('#theme-select').value === 'light'")
        print("Integrated navigation retained the viewer selection, zoom, revision and reducer view.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--approvals", type=Path)
    parser.add_argument("--live-root", type=Path, help="Separate read-only root for the optional live index")
    parser.add_argument("--live-index", type=Path, help="Also test --archive-enable-all with the full local index")
    parser.add_argument("--raw", type=Path, help="Frequency-switch RAW fixture for SSDDR navigation and standalone tests")
    parser.add_argument("--desktop-filenames", type=Path, help="Ordered Desktop survivors, one basename per line")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--firefox", default="firefox")
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    args = parser.parse_args()
    if not (args.manifest and args.approvals) and not (args.live_index and not args.manifest and not args.approvals):
        parser.error("Provide --manifest and --approvals, or --live-index for the live catalogue alone")
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    browser_port = free_port()
    with TemporaryDirectory() as work:
        directory = Path(work)
        downloads = directory / "downloads"
        downloads.mkdir()
        profile = directory / "profile"
        profile.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/fits");
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
""")
        def connect():
            try:
                return socket.create_connection(("127.0.0.1", browser_port), timeout=0.5)
            except OSError:
                return None

        with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                      "--marionette", "about:blank"], directory / "firefox.log", directory):
            with wait_for(connect, "Firefox did not start") as channel:
                channel.settimeout(45)
                browser = Browser(channel)
                browser.command("WebDriver:SetWindowRect", width=1440, height=920)
                missing = directory / "empty-root"
                missing.mkdir()
                pilot = ["--archive-manifest", str(args.manifest.absolute()),
                         "--archive-approvals", str(args.approvals.absolute())] if args.manifest else []
                pattern = str(SAMPLES[0].parent / "*.fits")
                root = directory / "live"
                band = root / "109.871+2.114" / "m_band"
                band.mkdir(parents=True)
                for sample, name in zip(SAMPLES[:3], ("a.fits", "b.fits", "c.fits")):
                    copyfile(sample, band / name)
                (band / "flagged_obs.dat").write_text("a.fits")
                index = directory / "index.zip"
                refresh_command = [args.launcher.absolute().with_name("rt4-archive-refresh"),
                                   "--root", root, "--index", index]
                subprocess.check_output(refresh_command)
                with ZipFile(index) as generation:
                    key, = json.loads(generation.read("index.json"))["datasets"]
                cases = [
                    ("live", ["--archive-root", root, "--archive-index", index, "--archive-enable", key]),
                    ("archive", ["--archive-root", str(args.root.absolute()), *pilot]),
                    ("failure", ["--archive-root", str(missing), *pilot, pattern]),
                    ("upload", []), ("glob", [pattern]),
                ]
                if not pilot:
                    cases = []
                if args.live_index:
                    cases.insert(0, ("all", ["--archive-root", (args.live_root or args.root).absolute(), "--archive-index",
                                             args.live_index.absolute(), "--archive-enable-all", "--integrated"]))
                if args.raw:
                    cases.insert(0, ("reducer", []))
                    cases.insert(0, ("handoff", ["--integrated", "--archive-root", root, "--archive-index", index,
                                                "--archive-enable-all"]))
                for mode, flags in cases:
                    port = free_port()
                    url = f"http://127.0.0.1:{port}"

                    def ready():
                        try:
                            with urlopen(url, timeout=5):
                                return True
                        except OSError:
                            return False

                    browser.command("WebDriver:DeleteAllCookies")
                    command = [str(args.launcher.absolute()), "--no-browser", "--port", str(port), *flags]
                    log = directory / "events.log"
                    if mode == "reducer":
                        command = [str(args.launcher.absolute().with_name("ssddr-online")), "--port", str(port)]
                    if mode in ("archive", "live", "all", "reducer", "handoff"):
                        command = [str(args.launcher.absolute().with_name("python")), "-c", OBSERVE, str(log), *command]
                    with process(command, directory / "viewer.log", directory):
                        wait_for(ready, "rt4fv did not start")
                        browser.command("WebDriver:Navigate", url=url)
                        if mode == "all":
                            all_live_datasets(browser, args, log)
                        elif mode == "handoff":
                            handoff(browser, url, args.raw, directory, index, downloads, log)
                        elif mode == "reducer":
                            check_header(browser, "SSDDR Online")
                            browser.theme("light")
                            browser.command("WebDriver:Refresh")
                            assert browser.js("return document.querySelector('#theme-select').value === 'light'")
                            assert browser.js("return !document.querySelector('#applications, #open-viewer')")
                            if args.screenshots:
                                browser.screenshot(args.screenshots / "standalone-ssddr.png")
                            finish_reduction(browser, args.raw)
                            target = directory / "standalone.fits"
                            download_result(browser, downloads).rename(target)
                            assert len(load_dataset([target])._spectra) == 1
                            print("Standalone SSDDR reduction and download passed.", flush=True)
                        elif mode == "archive":
                            archive(browser, url, args, log)
                        elif mode == "live":
                            live_archive(browser, band, index, refresh_command, log)
                        elif mode == "failure":
                            failed_replacement(browser)
                        else:
                            check_header(browser, "RT4SV++ Online")
                            assert not browser.js("return !!document.querySelector('#open-archive')")
                            if mode == "upload":
                                browser.files(*SAMPLES)
                                browser.click("#submit-files")
                            browser.until(PLOTS_READY, "Standalone viewer did not render")
                            browser.theme("light")
                            browser.until("return document.querySelector('#spectrum-chart').scientificPlot.frame.colors.surface === '#fff'",
                                          "Standalone plot did not adopt light theme")
                            assert browser.js("return document.querySelector('#observation-options').length") == len(SAMPLES)
                            print(f"Standalone {mode} passed.", flush=True)
                browser.command("WebDriver:DeleteSession")


if __name__ == "__main__":
    main()
