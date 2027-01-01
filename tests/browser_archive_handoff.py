"""Loopback managed launcher and real reductions. All writes use a private tree."""

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import time
from urllib.request import Request, urlopen

from ncu_salsa_rt4 import FitsSpectrum
import numpy as np
from astropy.io import fits

from rt4_online.archive_live import refresh

from browser_archive import compare_session, switch_frame
from browser_refresh import BAND, RAW, SNAPSHOT, prepare, run
from browser_smoke import PLOTS_READY, wait_for
from rt4_online.ssddr.calibration_tables import CalibrationCache, CachedPair, TableFiles

RAW_K = RAW.parents[4] / "simpleSingleDishDataReductor/tests/sample_data_k/g111p25_20170318.tar.bz2"
G30 = Path("30.400-0.296/m_band")
G12 = Path("12.889+0.489/m_band")
G111 = Path("111.255-0.769/k_band")


def compare_product(download, archived):
    assert sha256(download.read_bytes()).digest() == sha256(archived.read_bytes()).digest()
    a, b = [FitsSpectrum(str(p)).to_record() for p in (download, archived)]
    assert a.metadata == b.metadata
    for field in ("lhc", "rhc", "stokes_i", "stokes_v", "velocity"):
        left, right = getattr(a, field), getattr(b, field)
        np.testing.assert_array_equal(left, right)
        np.testing.assert_array_equal(np.isfinite(left), np.isfinite(right))
        np.testing.assert_array_equal(np.ma.getmaskarray(left), np.ma.getmaskarray(right))
    print(download.name, sha256(archived.read_bytes()).hexdigest(), a.channel_count, "channels", flush=True)


def downloads(browser, url, directory):
    # Independent HTTP download outside the instrumented handoff.
    cookie = next(c for c in browser.command("WebDriver:GetCookies") if c["name"] == "rt4_integrated_ssddr")
    headers = {"Cookie": cookie["name"] + "=" + cookie["value"],
               "X-CSRF-Token": browser.js("return document.querySelector('#archive-form').dataset.csrf")}
    with urlopen(Request(url + "ssddr/review/products", headers=headers)) as response:
        products = json.load(response)["products"]
    files = {}
    for product in products:
        entry = product["entry"]
        path = f"ssddr/review/{entry['id']}/fits/{product['token']}"
        with urlopen(Request(url + path, headers=headers)) as response:
            target = directory / response.headers.get_filename()
            data = response.read()
            if target.exists():
                assert target.read_bytes() == data
            else:
                target.write_bytes(data)
            files[entry["source"]] = target
    return files


def exercise(browser, url, root, state, *, g111_mode, replacements=False):
    prepare(browser, url)
    def viewer_snapshot():
        current = browser.js(SNAPSHOT)
        return {k: current[k] for k in ("revision", "ids", "selection", "range", "pol", "flags", "traces", "rms")}

    snapshot = viewer_snapshot()

    def parent():
        browser.command("WebDriver:SwitchToParentFrame")

    def reducer():
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")
        browser.until("return !document.querySelector('#open-archive').disabled", "Reducer busy")

    def staged(expected):
        browser.until("""return parent.location.hash === '#archive' ||
            document.querySelector('#status').dataset.kind === 'error'""", "No handoff")
        assert browser.js("return parent.location.hash") == "#archive", browser.js(
            "return document.querySelector('#status').textContent")
        traffic = browser.js("return window.transfers")
        assert traffic and all(t == "references" for t in traffic), traffic
        parent()
        browser.until("""return document.querySelector('#archive-import').open &&
            !document.querySelector('#import-picker').disabled""", "No archive review")
        statuses = browser.js("return [...document.querySelectorAll('[data-status]')].map(r=>r.dataset.status)")
        print("Review", statuses, flush=True)
        assert sorted(statuses) == sorted(expected), browser.js("return document.querySelector('#import-error').textContent")
        paths = list((state / "index.zip.imports").glob("batch-*/*/*.fits"))
        assert len(paths) == len(expected)
        for path in paths:
            assert sha256(path.read_bytes()).digest() == sha256((root.parent / path.name).read_bytes()).digest()
        note = browser.js("return document.querySelector('#import-calibration').textContent")
        if "Ready" in expected:
            assert "Outside calibration coverage" in note and "Jy" in note, note
            if len(expected) > 1:
                assert "Mixed calibration states" in note and "K" in note, note
        else:
            assert "Uncalibrated" in note and "K" in note, note

    def monitor():
        browser.js("""
            window.transfers = [];
            if (window.monitoring) return;
            window.monitoring = true;
            const send = window.fetch;
            window.fetch = (url, options) => {
                if (options?.method === 'POST' && String(url).endsWith('/review/archive')) {
                    const body = options.body;
                    const allowed = ['csrf', 'selection', 'action', 'generation'];
                    transfers.push(body instanceof URLSearchParams && [...body.keys()].every(k=>allowed.includes(k))
                        && body.getAll('selection').every(v=>/^[a-f0-9]{48}:[0-9]+:[a-f0-9]{48}$/.test(v))
                        ? 'references' : 'unexpected');
                } else if (options?.method === 'POST' || String(url).includes('/fits/')) transfers.push('unexpected');
                return send(url, options);
            };
            const xhr = XMLHttpRequest.prototype.send;
            XMLHttpRequest.prototype.send = function(body) { transfers.push('xhr'); return xhr.call(this, body); };
        """)

    def publish(path):
        browser.click("#import-all")
        assert browser.js("return document.querySelector('#import-confirm').open")
        assert not path.exists()
        browser.click("#import-commit")
        browser.until("return document.querySelector('#import-message').textContent.includes('Imported 1')",
                      "No publication")
        browser.click("#import-cancel")
        browser.until("return !document.querySelector('#archive').inert", "No catalogue")
        compare_product(root.parent / path.name, path)

    parent()
    reducer()
    for pol in ("LHC", "RHC"):
        if pol == "RHC":
            browser.until("return !document.querySelector('#accept').disabled", "No RHC scan")
            browser.click("#accept")
        browser.until("return !document.querySelector('#summary-tab').disabled", "No summary")
        browser.click("#summary-tab")
        browser.until("return !document.querySelector('#confirm').disabled", "No confirmation")
        browser.click("#confirm")
    browser.until("return !document.querySelector('#archive-product').disabled", "Manual export unavailable")
    manual = downloads(browser, url, root.parent)["g30p398"]
    monitor()
    browser.click("#archive-product")
    staged(["New source"])
    assert not (root / G30).exists()
    browser.click("#import-keep")
    reducer()
    browser.click("#archive-product")
    browser.until("return document.querySelector('#archive-transfer-dialog').open", "No pending decision")
    browser.click("#archive-transfer-dialog [value=cancel]")
    browser.until("return !document.querySelector('#archive-product').disabled", "Cancel failed")
    assert browser.js("return parent.location.hash") == "#ssddr"
    browser.click("#archive-product")
    browser.until("return document.querySelector('#archive-transfer-dialog').open", "Pending batch lost")
    browser.click("#archive-continue")
    staged(["Duplicate", "Duplicate"])
    browser.click("#import-keep")
    reducer()
    browser.click("#archive-product")
    browser.until("return document.querySelector('#archive-transfer-dialog').open", "Missing replacement choice")
    browser.click("#archive-replace")
    staged(["New source"])
    flags = root.parent / "flagged_obs.dat"
    flags.write_bytes(b"future.fits\r\n")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"), text=str(flags))
    browser.until("return !document.querySelector('#import-flags').hidden", "List missing")
    browser.js("""
        const name = document.querySelector('#import-groups input[data-group]');
        name.value = '30.400-0.296';
        name.dispatchEvent(new Event('input'));
    """)
    browser.click("#import-check")
    browser.until("return !!document.querySelector('#import-groups input[type=checkbox]:enabled')", "No new group")
    browser.click("#import-groups input[type=checkbox]")
    publish(root / G30 / manual.name)
    assert (root / G30 / flags.name).read_bytes() == flags.read_bytes()
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    assert snapshot == viewer_snapshot()
    parent()
    reducer()
    browser.click("#archive-product")
    staged(["Duplicate"])
    browser.click("#import-cancel")
    if replacements:
        # Stage a changed primary card through the picker, then restore the
        # exact reducer product through the normal direct handoff.
        variant = root.parent / "variant.fits"
        with fits.open(manual) as hdus:
            hdus[0].header["VERSION"] = "test-only variant"
            hdus.writeto(variant)
        browser.click("#add-observations")
        browser.until("return !document.querySelector('#import-picker').disabled", "Picker unavailable")
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"), text=str(variant))
        target = root / G30 / manual.name
        for expected in (variant, manual):
            if expected == manual:
                reducer()
                monitor()
                browser.click("#archive-product")
                staged(["Replacement available"])
            browser.until("return !document.querySelector('#import-replace-all').disabled", "No replacement")
            browser.click("#import-replace-all")
            browser.click("#import-commit")
            browser.until("return document.querySelector('#import-message').textContent.includes('Replaced 1')",
                          "No replacement publication")
            assert target.read_bytes() == expected.read_bytes()
            browser.click("#import-cancel")
            browser.until("return !document.querySelector('#archive').inert", "No catalogue")
        saved = sorted(p.read_bytes() for p in (state / "index.zip.versions").glob("*/*.fits"))
        assert saved == sorted([manual.read_bytes(), variant.read_bytes()])
        print("Direct SSDDR replacement retained both originals", flush=True)
    reducer()
    browser.click("#back-workspace")
    more = [RAW.with_name("g12p89_20160517.tar.bz2"), RAW_K]
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text="\n".join(map(str, more)))
    browser.until("""return document.querySelectorAll('#archive-rows tr').length === 3 &&
        !document.querySelector('#archive').disabled""", "RAW upload")
    browser.click("#archive-rows tr:nth-child(3) td:nth-child(2)")
    browser.js("""
        const mode = document.querySelector('#observing-mode');
        mode.value=arguments[0]; mode.dispatchEvent(new Event('change'));
    """, g111_mode)
    browser.until("return !document.querySelector('#archive').disabled", "Mode not set")
    browser.click("#archive-rows tr:first-child input")
    browser.click("#archive-rows tr:last-child input")
    browser.click("#archive-selected")
    browser.until("return document.querySelector('#archive-transfer-dialog').open", "No mixed summary")
    note = browser.js("return document.querySelector('#archive-transfer-note').textContent")
    assert "Total selected 2" in note and "Ready for transfer 1" in note and "Not yet reduced 1" in note, note
    monitor()
    browser.click("#archive-continue")
    staged(["Duplicate"])
    browser.click("#import-cancel")
    reducer()
    assert browser.js("return document.querySelectorAll('#archive-rows input:checked').length") == 2
    browser.click("#clear-selected")
    browser.click("#reduce-all")
    browser.js("""
        const policy = document.querySelector('#auto-policy');
        policy.value = 'none'; policy.dispatchEvent(new Event('change'));
    """)
    browser.click("#auto-submit")
    browser.until("""return !document.querySelector('#auto-dialog').open &&
        !document.querySelector('#archive-rows input').disabled
    """, "Cannot access completed row")
    browser.click("#archive-rows tr:first-child input")
    assert browser.js("return !document.querySelector('#cancel-batch').hidden")
    monitor()
    browser.click("#archive-selected")
    staged(["Duplicate"])
    browser.click("#import-cancel")
    reducer()
    browser.click("#clear-selected")
    wait_for(lambda: browser.js("return !document.querySelector('#dismiss-batch').hidden"),
             "Automatic reductions unfinished", timeout=120)
    print(browser.js("return document.querySelector('#batch-counts').textContent"), flush=True)
    # Exercise the genuine endpoint coverage warning on the G12 product.
    browser.click("#archive-rows tr:nth-child(2) td:nth-child(2)")
    browser.click("#auto-selected")
    browser.click("#auto-replace")
    browser.js("""
        const policy = document.querySelector('#auto-policy');
        policy.value = 'endpoint'; policy.dispatchEvent(new Event('change'));
    """)
    browser.click("#auto-submit")
    browser.until("""return !document.querySelector('#dismiss-batch').hidden &&
        document.querySelector('#batch-current').textContent === 'Review required' &&
        document.querySelector('#batch-counts').textContent.startsWith('Total 1 · Successful 0 · With warnings 1') &&
        !!document.querySelector('#archive-rows .calibration-warning') &&
        !document.querySelector('#archive-reduced').disabled""", "Endpoint reduction failed")
    files = downloads(browser, url, root.parent)
    assert len(files) == 3
    auto = files["g12p89"]
    browser.js("""
        const headers = {'X-CSRF-Token': document.querySelector('#archive-form').dataset.csrf};
        fetch('/ssddr/review/products', {headers}).then(r => r.json()).then(data => {
            const row = data.products.find(p => p.entry.source === 'g30p398');
            window.originalRef = [row.entry.id, row.entry.revision, row.token].join(':');
        });
    """)
    browser.until("return !!window.originalRef", "Missing product reference")
    reference = browser.js("return window.originalRef")
    monitor()
    browser.click("#archive-reduced")
    staged(["Duplicate", "Ready", "New source"])

    def proposals():
        return sorted(browser.js("""
            return [...document.querySelectorAll('#import-list tbody tr')].map(r =>
                [r.cells[1].textContent, r.cells[5].textContent, r.querySelector('[data-status]').dataset.status]);
        """))

    internal = proposals()
    browser.click("#import-cancel")
    browser.until("return !document.querySelector('#archive-import').open", "Cancellation failed")
    # Independent control using the three original HTTP downloads via A.1.
    browser.click("#add-observations")
    browser.until("return !document.querySelector('#import-picker').disabled", "Cannot start upload")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"),
                    text="\n".join(map(str, files.values())))
    browser.until("return document.querySelectorAll('#import-list [data-status]').length === 3", "No review")
    assert proposals() == internal
    browser.click("#import-cancel")
    reducer()
    browser.click("#archive-rows tr:nth-child(2) input")
    browser.click("#archive-rows tr:nth-child(3) input")
    browser.click("#archive-selected")
    staged(["New source", "Ready"])
    browser.click("#import-cancel")
    reducer()
    browser.click("#archive-rows tr:nth-child(3) input")
    browser.click("#archive-selected")
    staged(["Ready"])
    publish(root / G12 / auto.name)
    reducer()
    assert downloads(browser, url, root.parent) == files
    water = files["g111p25"]
    assert water.name == "g111p25_578309454.fits"
    header = fits.getheader(water, 1)
    assert header["NAXIS2"] == (4096 if g111_mode == "on-off" else 2048)
    assert header["OBJECT"] == "g111p25" and header["DATE-OBS"] == "2017-03-18T22:28:13"
    assert header["MOLECULE"] == "H2O 22235" and (header["BBC1"], header["BBC2"]) == (3, 4)
    assert header["TUNIT1"] == header["TUNIT2"] == "K"
    assert all(header[k] == 22235080000 for k in ("FREQ", "FREQ1", "FREQ2", "RESTFRQ"))
    browser.click("#clear-selected")
    browser.click("#archive-rows tr:nth-child(3) input")
    browser.click("#archive-selected")
    staged(["New source"])
    browser.js("""
        const name = document.querySelector('#import-groups input[data-group]');
        name.value = '111.255-0.769';
        name.dispatchEvent(new Event('input'));
    """)
    browser.click("#import-check")
    browser.until("return !!document.querySelector('#import-groups input[type=checkbox]:enabled')", "No K group")
    assert "/k_band/" in browser.js("return document.querySelector('#import-groups').textContent")
    browser.click("#import-groups input[type=checkbox]")
    publish(root / G111 / water.name)
    assert not refresh(root, state / "index.zip")["published"]
    browser.js("""
        const search = document.querySelector('#archive-search');
        search.value = 'H2O 22235'; search.dispatchEvent(new Event('input'));
    """)
    assert browser.js("return document.querySelector('#archive-bands [aria-selected=true]').textContent") == "K"
    assert "22235080000 Hz" in browser.js("return document.querySelector('article:not([hidden])').textContent")
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "No water dataset")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "No plot")
    compare_session(browser, url.rstrip("/"), [dict(path=water.name,
                    mjd_utc=FitsSpectrum(str(water)).to_record().metadata.mjd)], root.parent)
    parent()
    reducer()
    browser.click("#clear-selected")
    browser.click("#archive-rows tr:nth-child(2) input")
    # Another request in this session resets the selected product before the click.
    browser.js("""
        const headers = {'X-CSRF-Token': document.querySelector('#archive-form').dataset.csrf};
        fetch('/ssddr/review/products', {headers}).then(r => r.json()).then(data => {
            const row = data.products.find(p => p.entry.source === 'g12p89').entry;
            return fetch('/ssddr/review/' + row.id + '/reset', {method:'POST',
                headers:{...headers, 'Content-Type':'application/json'}, body:JSON.stringify({revision:row.revision})});
        }).then(r => window.resetDone = r.ok);
    """)
    browser.until("return window.resetDone", "Concurrent reset failed")
    browser.click("#archive-selected")
    browser.until("return document.querySelector('#status').dataset.kind === 'error'", "Missing stale error")
    assert browser.js("return parent.location.hash") == "#ssddr"
    assert (root / G12 / auto.name).read_bytes() == auto.read_bytes()
    parent()
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Catalogue busy")
    browser.js("""
        const search = document.querySelector('#archive-search');
        search.value = 'g30p398'; search.dispatchEvent(new Event('input'));
    """)
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "No viewer")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "No plot")
    compare_session(browser, url.rstrip("/"), [dict(path=manual.name,
                    mjd_utc=FitsSpectrum(str(manual)).to_record().metadata.mjd)], root.parent)
    parent()
    # The reducer cookie is scoped to /ssddr. Delete both cookies from a
    # matching URL and prove we obtained an independent owner.
    browser.command("WebDriver:Navigate", url=url + "ssddr/")
    old = browser.js("return document.querySelector('#archive-form').dataset.csrf")
    browser.command("WebDriver:DeleteAllCookies")
    browser.command("WebDriver:Navigate", url=url + "?fresh=1#ssddr")
    switch_frame(browser, "ssddr")
    assert old != browser.js("return document.querySelector('#archive-form').dataset.csrf")
    browser.js("""
        const headers = {'X-CSRF-Token': document.querySelector('#archive-form').dataset.csrf};
        const body = new URLSearchParams({action:'new', generation:'', selection:arguments[0],
            csrf:frameElement.archiveCredentials()});
        fetch('/ssddr/review/archive', {headers, method:'POST', body}).then(r => window.denied = r.status);
    """, reference)
    browser.until("return !!window.denied", "Isolation check timed out")
    assert browser.js("return window.denied") == 404, browser.js("return window.denied")
    print("Independent browser session denied", flush=True)


def ordinary(browser, url, root, state):
    water = root.parent / "g111p25_578309454.fits"
    browser.command("WebDriver:Navigate", url=url)
    browser.click("#add-observations")
    browser.until("return !document.querySelector('#import-picker').disabled", "Cannot start upload")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"), text=str(water))
    browser.until("return !!document.querySelector('#import-list [data-status=\"New band\"]')", "No K band")
    browser.click("#import-groups input[type=checkbox]")
    browser.click("#import-all")
    browser.click("#import-commit")
    browser.until("return document.querySelector('#import-message').textContent.includes('Imported 1')",
                  "No publication")
    compare_product(water, root / G111 / water.name)
    assert not refresh(root, state / "index.zip")["published"]
    print("Ordinary picker added the K band to G111", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--replacements", action="store_true")
    parser.add_argument("--g111-mode", choices=("on-off", "frequency-switch"), default="frequency-switch",
                        help="PI-confirmed FS by default. ON/OFF is a forced computational stress test.")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        for band, pattern, count in [(Path(BAND), "g24p461*.fits", 109), (G12, "g12p89_58532337_AVR.fits", 1)]:
            (root / band).mkdir(parents=True)
            for path in sorted((args.archive / band).glob(pattern))[:count]:
                copyfile(path, root / band / path.name)
        CalibrationCache(tmp / "cache/ssddr-online/calibration")._publish(CachedPair(time(),
            TableFiles("CALTAB_M", b"7000 2\n7200 4\n", b"7000 3\n7200 5\n")))
        run(tmp, root, tmp / "state", check=partial(exercise, g111_mode=args.g111_mode, replacements=args.replacements),
            interval=3600, settings=f"RT4_ARCHIVE_ALLOW_UPLOADS=1\nRT4_ARCHIVE_ALLOW_REPLACEMENTS={int(args.replacements)}\n")
        second = tmp / "picker"
        band = G111.parent / "m_band"
        (second / "copy" / band).mkdir(parents=True)
        seed = args.archive / band / "g111p25_57624460_AVR.fits"
        copyfile(seed, second / "copy" / band / seed.name)
        water = tmp / "g111p25_578309454.fits"
        copyfile(water, second / water.name)
        run(second, second / "copy", second / "state", check=ordinary, interval=3600,
            settings="RT4_ARCHIVE_ALLOW_UPLOADS=1\n")
