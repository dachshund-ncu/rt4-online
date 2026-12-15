"""Real Firefox acceptance for multiple live observations, calibration and FITS downloads."""

from hashlib import sha256
from io import BytesIO
from shutil import copyfile
from zipfile import ZipFile

from astropy.io import fits
import numpy as np

from browser_smoke import wait_for
from browser_ssddr_review import desktop_reference, dismiss_calibration_download


DESKTOP_TABLES = '''
import json
from pathlib import Path
from sys import argv, stdin

import numpy as np
from ncu_salsa_rt4 import initialize_astronomy
from simpleSingleDishDataReductor.data.calibration_cache import CalibrationCache
from simpleSingleDishDataReductor.data.programmatic import load_session
from simpleSingleDishDataReductor.data.review import BaselineSettings

astronomy, target, archive, tables = map(Path, argv[1:])
state = json.load(stdin)
initialize_astronomy(iers_a=astronomy / "finals2000A.all", iers_b=astronomy / "eopc04.1962-now",
                     ut1_iers_b=astronomy / "bundled-eopc04.1962-now", leap_seconds=astronomy / "Leap_Second.dat",
                     de430=astronomy / "de430.bsp")
pols = ("LHC", "RHC")
rows = state["polarizations"]
session = load_session(archive, False, False, tuple(rows[pol]["bbc"] for pol in pols))
cache = CalibrationCache(directory=target.parent / "desktop-calibration")
session.replace_calibration_tables(cache.refresh() if tables.name == "remote"
                                   else cache.publish_import(cache.prepare_import(tables)))
indices = {pair["id"]: i for i, pair in enumerate(state["pairs"])}
preview = {}
for pol in pols:
    session.select_polarization(pol, fresh_scans=True)
    for i, pair in enumerate(state["pairs"]):
        assert [x.filename for x in session.prepared_observation.pairs[i].members] == [x["name"] for x in pair["members"]]
        if rows[pol]["decisions"].get(pair["id"], {}).get("status") == "rejected":
            session.discardFromStack(i)
    for key in rows[pol]["order"]:
        decision = rows[pol]["decisions"][key]
        spec = decision["fit"]
        assert not decision["edits"]
        fit = BaselineSettings(spec["degree"], tuple(map(tuple, spec["bounds"])), spec["edge"])
        session.addToStack(indices[key], baseline=fit)
    session.calculateSpectrumFromStack(pol)
    session.prepare_table_calibration(pol == "LHC", use_nearest=True)
    session.calibrate(pol == "LHC")
    assert session.applied_coefficients[pol] == rows[pol]["factor"]
    if tables.name == "remote":
        preview[pol] = session.finalFitRes.copy()
    session.clearStack(pol, export=pol == "RHC", destination=target, overwrite=False)
if preview:
    np.savez(target.with_suffix(".npz"), **preview)
'''


def exercise_workspace(browser, url, root, astronomy, downloads, invalid, salsa, desktop, desktop_python,
                       desktop_source, desktop_salsa, compare, screenshots):
    archives = salsa / "tests/data/archives"
    first, second = (archives / name for name in ("g30p398_20160517.tar.bz2", "g12p89_20160517.tar.bz2"))
    other_raw = archives / "g23p207_20180120.tar.bz2"
    duplicate = root / "same-filename" / first.name
    duplicate.parent.mkdir()
    copyfile(other_raw, duplicate)
    originals = {path: sha256(path.read_bytes()).digest() for path in (first, second, other_raw)}
    tables = root / "CALTAB_M"
    tables.mkdir()
    left, right = tables / "CALTAB_L1", tables / "CALTAB_R1"
    left.write_text("7500 2\n7600 4\n", encoding="ascii")
    right.write_text("7500 3\n7600 5\n", encoding="ascii")

    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        window.requests = [];
        const fetchReview = window.fetch;
        window.fetch = async (url, options) => {
            const request = typeof options?.body === 'string' ? JSON.parse(options.body) : {};
            const entry = {url: new URL(url, location.href).pathname, method: options?.method || 'GET', request};
            requests.push(entry);
            const response = await fetchReview(url, options);
            if (response.headers.get('content-type')?.includes('application/json')) {
                entry.body = await response.clone().json().catch(() => null);
            }
            if (request.view === 'final' && entry.url.includes('/' + window.holdFinal + '/')) {
                window.holdFinal = null;
                await new Promise(resolve => { window.releaseFinal = resolve; });
            }
            return response;
        };
        const script = document.createElement('script');
        script.type = 'module';
        script.textContent = `
            import {SpectrumPlot} from '/static/review_plot.js';
            const draw = SpectrumPlot.prototype.draw;
            window.summaryPlots = {};
            SpectrumPlot.prototype.draw = function () {
                draw.call(this);
                if (this.canvas.id === 'final-plot' && this.data &&
                        !this.canvas.closest('[hidden]')) {
                    summaryPlots[this.canvas.id] = this.data;
                }
            };
        `;
        document.head.append(script);
    """)

    def capture(name):
        if screenshots:
            browser.screenshot(screenshots / f"manual-{name}.png")

    def ready():
        browser.until("return !document.querySelector('#open-archive').disabled", "workspace action did not finish")
        error = browser.js("return document.querySelector('#status').dataset.kind === 'error' && document.querySelector('#status').textContent")
        assert not error, error

    def snapshot(identifier):
        return browser.js("""
            return [...requests].reverse().find(entry => entry.body?.state?.id === arguments[0])?.body.state;
        """, identifier)

    def select_entry(identifier):
        browser.click(f'tr[data-observation="{identifier}"] td:first-child')
        assert browser.js("""
            return [...document.querySelectorAll('#archive-rows [aria-selected=true]')].map(row => row.dataset.observation);
        """) == [identifier]

    def open_entry(identifier):
        select_entry(identifier)
        browser.click("#open-archive")
        ready()
        browser.until("return !document.querySelector('#workspace').hidden", "selected observation did not open")
        assert snapshot(identifier)["id"] == identifier

    def wait_scan(pol):
        browser.until(f"""
            return document.querySelector('#work-title').textContent.startsWith('{pol} · Pair ') &&
                document.querySelector('#scan-plots').getAttribute('aria-busy') === 'false';
        """, f"{pol} scan did not become current")

    def decide(pair, button):
        browser.js("document.querySelector(`#pair-list [data-pair='${arguments[0]}']`).click()", pair)
        browser.click(button)
        ready()

    def summary(identifier, pol):
        browser.until(f"""
            return document.querySelector('#work-title').textContent === '{pol} · Stack summary' &&
                !!document.querySelector('#final-plot').getClientRects().length;
        """, f"{pol} summary did not open")
        state = snapshot(identifier)
        assert state["polarizations"][pol]["summary"] and not state["polarizations"][pol]["confirmed"]
        return state

    def finish_review(identifier, pol, *, last_rejected):
        wait_scan(pol)
        keys = [pair["id"] for pair in snapshot(identifier)["pairs"]]
        order = list(reversed(keys))
        order.remove(keys[1])
        order.append(keys[1])
        accepted = keys[-1] if last_rejected else keys[1]
        for pair in order[:-1]:
            decide(pair, "#accept" if pair == accepted else "#discard")
            assert "Pair" in browser.js("return document.querySelector('#work-title').textContent")
        decide(order[-1], "#discard" if last_rejected else "#accept")
        state = summary(identifier, pol)
        assert state["polarizations"][pol]["order"] == [accepted]
        assert len(state["polarizations"][pol]["decisions"]) == len(keys)
        return state

    def downloaded(name):
        path = downloads / name
        return wait_for(lambda: path if path.is_file() and path.stat().st_size and not list(downloads.glob("*.part")) else None,
                        f"Firefox did not download {name}", timeout=40)

    def zip_requests():
        return browser.js("return requests.filter(x => x.url === '/review/fits.zip' && x.method === 'POST').length")

    assert browser.js("return document.querySelector('#archive').multiple")
    assert not browser.js("return document.querySelector('#disable-tables').checked")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"),
                    text="\n".join(map(str, (first, invalid, second, duplicate))))
    ready()
    ids = browser.js("""
        return [...document.querySelectorAll('#archive-rows tr')].map(row => [row.dataset.observation, row.cells[0].textContent]);
    """)
    assert [name for _, name in ids] == [first.name, second.name, duplicate.name], ids
    a, b, c = [identifier for identifier, _ in ids]
    assert len({a, b, c}) == 3
    assert invalid.name in browser.js("return document.querySelector('#archive-errors').textContent")
    assert not browser.js("return requests.some(entry => entry.url.endsWith('/open'))")
    browser.click("#download-all")
    ready()
    assert browser.js("return document.querySelector('#status').textContent") == "No observations are ready to export."
    assert zip_requests() == 0 and not (downloads / "ssddr-fits.zip").exists()
    select_entry(b)
    capture("workspace-picker")

    open_entry(c)
    wait_scan("LHC")
    assert snapshot(c)["source"] != first.name.split("_")[0]
    keys = [pair["id"] for pair in snapshot(c)["pairs"]]
    for pair in reversed(keys):
        decide(pair, "#discard")
    assert "All scans were rejected" in browser.js("return document.querySelector('#status').textContent")
    assert "Pair" in browser.js("return document.querySelector('#work-title').textContent")
    assert browser.js("return document.querySelector('#summary-tab').disabled")
    decide(keys[0], "#accept")
    browser.click("#summary-tab")
    ready()
    summary(c, "LHC")
    assert browser.js("return document.querySelector('#confirm').disabled")
    assert "manual Jy/K coefficient" in browser.js("return document.querySelector('#calibration-status').textContent")
    dismiss_calibration_download(browser)
    browser.click("#manual-factor")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#factor"), text="1.7")
    browser.click('#calibration-form button[type="submit"]')
    ready()
    assert snapshot(c)["polarizations"]["LHC"]["factor"] == 1.7
    browser.click("#back-workspace")

    open_entry(a)
    wait_scan("LHC")
    assert not snapshot(a)["polarizations"]["LHC"]["decisions"]
    assert snapshot(a)["automatic_calibration"]
    browser.click("#back-workspace")
    browser.js("window.holdFinal = arguments[0]", c)
    open_entry(c)
    browser.until("return !!window.releaseFinal", "the suspended calibration preview did not arrive")
    assert snapshot(c)["polarizations"]["LHC"]["factor"] == 1.7
    browser.click("#back-workspace")
    assert browser.js("return document.querySelector('#archive-rows [aria-selected=true]').dataset.observation") == c
    browser.click("#remove-archive")
    browser.command("WebDriver:DismissAlert")
    assert browser.js("return document.querySelectorAll('#archive-rows tr').length") == 3
    browser.click("#remove-archive")
    browser.command("WebDriver:AcceptAlert")
    ready()
    browser.js("window.releaseFinal()")
    assert browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(row => row.dataset.observation)") == [a, b]
    assert browser.js("return document.querySelector('#workspace').hidden")
    capture("after-removal")

    def select_bbcs():
        browser.js("""
            const select = document.querySelector('#bbc-rhc');
            select.value = '2';
            select.dispatchEvent(new Event('change'));
        """)
        ready()

    open_entry(a)
    select_bbcs()
    browser.click(".menubar details:nth-of-type(2) summary")
    browser.click("#menu-tables")
    assert browser.js("return document.querySelector('#tables-form select').value") == "CALTAB_M"
    for name, path in (("lhc", left), ("rhc", right)):
        browser.command("WebDriver:ElementSendKeys", id=browser.element(f'#tables-form input[name="{name}"]'), text=str(path))
    browser.click('#tables-form button[type="submit"]')
    ready()
    finish_review(a, "LHC", last_rejected=True)
    browser.click("#pairs-tab")
    wait_scan("LHC")
    browser.click("#summary-tab")
    summary(a, "LHC")

    def calibrated(identifier, pol, expected):
        item = snapshot(identifier)
        result = browser.js("""
            return [...requests].reverse().find(entry =>
                entry.body?.state?.id === arguments[0] && entry.body.plots?.calibrated &&
                (entry.request.pol === arguments[1] || entry.body.state.stage === arguments[1])).body.plots;
        """, identifier, pol)
        assert result["calibration"]["method"] == "INTERP" and result["calibrated"]["unit"] == "Jy"
        assert result["calibration"]["factor"] == expected == item["polarizations"][pol]["factor"]
        unscaled = next(trace["samples"] for trace in result["final"]["traces"] if trace["name"] == "Corrected")
        probe = result["calibrated"]["traces"][0]["samples"][123]
        wait_for(lambda: browser.js("return summaryPlots['final-plot']?.traces[0].samples[123] === arguments[0]", probe),
                 f"{pol} calibrated samples did not reach the canvas")
        painted = browser.js("return summaryPlots['final-plot'].traces[0].samples")
        np.testing.assert_array_equal(painted, np.asarray(unscaled) * expected)
        assert "Jy" in browser.js("return summaryPlots['final-plot'].unit")
        return np.asarray(painted)

    expected = np.interp(snapshot(a)["mjd"], [57500, 57600], [2, 4])
    lhc = calibrated(a, "LHC", expected)
    capture("calibrated-lhc")
    browser.click("#use-tables")
    ready()
    np.testing.assert_array_equal(calibrated(a, "LHC", expected), lhc)
    browser.click("#confirm")
    ready()
    finish_review(a, "RHC", last_rejected=False)
    expected_rhc = np.interp(snapshot(a)["mjd"], [57500, 57600], [3, 5])
    rhc = calibrated(a, "RHC", expected_rhc)
    print(f"Canvas and FITS calibration factors at MJD {snapshot(a)['mjd']:.12f} were {expected:.12f} and {expected_rhc:.12f} Jy/K")
    browser.click("#confirm")
    ready()
    assert snapshot(a)["completed"]
    browser.click("#download")
    ready()
    link = browser.js("return [...requests].reverse().find(entry => entry.body?.download).body")
    single = downloaded(link["filename"])
    with fits.open(single) as hdus:
        data = hdus[1]
        assert data.columns.units == ["Jy", "Jy"]
        for i, (row, factor) in enumerate(((lhc, expected), (rhc, expected_rhc)), 1):
            np.testing.assert_array_equal(data.data[f"Pol {i}"], row[::-1].astype(np.float32))
            assert data.header[f"CALCOEF{i}"] == factor
            assert data.header[f"CALMETH{i}"] == "INTERP"
    reference = desktop_reference(root, astronomy, desktop, desktop_python, first, snapshot(a), source=desktop_source,
                                  salsa=desktop_salsa, script=DESKTOP_TABLES, arguments=(tables,))
    assert reference is not None, "Desktop 1.40 environment is unavailable"
    compare(single, reference, table_imports=True)

    browser.click("#back-workspace")
    select_entry(b)
    assert not browser.js("return document.querySelector('#disable-tables').checked")
    browser.click("#disable-tables")
    open_entry(b)
    wait_scan("LHC")
    assert not snapshot(b)["automatic_calibration"] and not snapshot(b)["available_tables"]
    select_bbcs()
    for pol in ("LHC", "RHC"):
        keys = [pair["id"] for pair in snapshot(b)["pairs"]]
        decide(keys[0], "#accept")
        browser.click("#summary-tab")
        ready()
        summary(b, pol)
        assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
        browser.until("return summaryPlots['final-plot']?.unit === 'Antenna temperature (K)'", "K preview did not draw")
        browser.click("#confirm")
        ready()
        if pol == "LHC":
            wait_scan("RHC")
    assert snapshot(b)["completed"]
    browser.click("#back-workspace")
    select_entry(a)
    capture("completed-workspace")
    browser.click("#download-all")
    ready()
    assert not browser.js("return document.querySelector('#fits-collection-dialog').open")
    assert zip_requests() == 1
    zipped = downloaded("ssddr-fits.zip").rename(downloads / "two-completed.zip")
    with ZipFile(zipped) as archive:
        assert len(archive.namelist()) == len(set(archive.namelist())) == 2
        assert archive.read(link["filename"]) == single.read_bytes()
        [other] = [name for name in archive.namelist() if name != link["filename"]]
        other_bytes = archive.read(other)
        with fits.open(BytesIO(other_bytes)) as hdus:
            hdus.verify("exception")
            assert hdus[1].columns.units == ["K", "K"]
            assert hdus[1].header["OBJECT"] == snapshot(b)["source"]
            assert hdus[1].header["CALMETH1"] == hdus[1].header["CALMETH2"] == "NONE"

    open_entry(a)
    browser.click('[data-stage="LHC"]')
    wait_scan("LHC")
    decide(snapshot(a)["polarizations"]["LHC"]["order"][0], "#reject")
    browser.js("fetch(arguments[0]).then(response => { window.oldFITS = response.status; })", link["download"])
    browser.until("return window.oldFITS === 404", "the changed entry's old product was still available")
    browser.click("#back-workspace")
    browser.click("#download-all")
    browser.until("return document.querySelector('#fits-collection-dialog').open", "partial ZIP confirmation did not open")
    assert browser.js("return document.querySelector('#fits-collection-note').textContent") == (
        "1 of 2 observations are ready. The ZIP will contain 1 FITS file. The 1 unfinished observation will be skipped."
    )
    assert browser.js("return document.querySelector('#confirm-fits-collection').textContent") == "Download 1 FITS file"
    capture("partial-zip")
    browser.click("#cancel-fits-collection")
    ready()
    assert zip_requests() == 1 and not (downloads / "ssddr-fits.zip").exists()
    browser.click("#download-all")
    browser.until("return document.querySelector('#fits-collection-dialog').open", "partial ZIP confirmation did not reopen")
    browser.click("#confirm-fits-collection")
    ready()
    assert zip_requests() == 2
    with ZipFile(downloaded("ssddr-fits.zip")) as archive:
        assert archive.namelist() == [other]
        assert archive.read(other) == other_bytes
    assert all(sha256(path.read_bytes()).digest() == digest for path, digest in originals.items())
    print("Firefox passed multi-file selection, independent review, removal, both automatic summaries, calibration and FITS ZIP")
    print("PASS ZIP with no ready observations, all ready, partial cancellation and partial confirmation with exact FITS contents")
