"""Real Firefox/Waitress automation on disposable copies, standalone and integrated."""

import os
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

from astropy.io import fits
import numpy as np

from browser_archive import OBSERVE, switch_frame
from browser_smoke import PLOTS_READY, wait_for
from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument

# No external acquisition. Offer a deterministic out-of-coverage local table.
LAUNCHER = OBSERVE.replace("    return factory(config=", """
    import os
    from time import time, sleep, monotonic
    from rt4_online.ssddr.worker_process import ViewWorker

    # Keep cancellation deterministic even on machines that finish inference
    # faster than Firefox can click Remove and Reset.
    run_worker = ViewWorker.run
    def controlled_run(self, directory):
        deadline = monotonic() + 10
        while (scratch / "hold").exists() and monotonic() < deadline:
            if (directory / "cancel").exists():
                break
            sleep(.01)
        return run_worker(self, directory)
    ViewWorker.run = controlled_run
    from rt4_online.ssddr.calibration_tables import CalibrationCache, CachedPair, TableFiles
    kwargs["astronomy_dir"] = os.environ["SSDDR_TEST_ASTRONOMY"]
    CalibrationCache(scratch / "tables")._publish(CachedPair(time(),
        TableFiles("CALTAB_M", b"7000 2\\n7200 4\\n", b"7000 3\\n7200 5\\n")))
    return factory(config=""")


def exercise(browser, home, downloads, integrated):
    desktop = Path(__file__).resolve().parents[2] / "simpleSingleDishDataReductor/tests"
    fs = desktop / "sample_data/g30p398_20160517.tar.bz2"
    # Forced ON/OFF stress, acquired in FS.
    onoff = desktop / "sample_data_k/g111p25_20170318.tar.bz2"
    copies = [home / f"case{i}.tar.bz2" for i in range(5)]
    for target, source in zip(copies, [fs, fs, onoff, fs, fs], strict=True):
        copyfile(source, target)
    rows = [f"#archive-rows tr:nth-child({i})" for i in range(1, 6)]
    review = ReviewBrowser(browser)

    def choose(i):
        browser.click(rows[i] + " td:nth-child(2)")

    def upload(paths, count):
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text="\n".join(map(str, paths)))
        browser.until(f"return document.querySelectorAll('#archive-rows tr').length === {count} && "
                      "!document.querySelector('#archive').disabled", "upload failed")

    def start(all=False, policy="inherit"):
        browser.click("#reduce-all" if all else "#auto-selected")
        assert browser.js("return document.querySelector('#auto-dialog').open")
        browser.js("""
            const policy = document.querySelector('#auto-policy');
            policy.value = arguments[0];
            policy.dispatchEvent(new Event('change'));
        """, policy)
        browser.click("#auto-submit")
        browser.until("return !document.querySelector('#auto-dialog').open && "
                      "!document.querySelector('#cancel-batch').hidden && "
                      "!document.querySelector('#batch-panel').hidden", "batch did not start")

    def finished(total, failed=0, skipped=0, cancelled=0):
        browser.until("return document.querySelector('#cancel-batch').hidden", "batch stuck")
        result = browser.js("return document.querySelector('#batch-counts').textContent")
        counts = {field.rsplit(" ", 1)[0]: int(field.rsplit(" ", 1)[1]) for field in result.split(" · ")}
        assert [counts[key] for key in ("Total", "Failed", "Skipped", "Cancelled")] == [
            total, failed, skipped, cancelled], counts
        assert counts["Successful"] + counts["With warnings"] + failed + cancelled == total
        if failed:
            assert browser.js("return document.querySelector('#batch-current').textContent") == "Review required"
        print("integrated" if integrated else "standalone", result, flush=True)

    def viewer():
        browser.until("return parent.location.hash === '#viewer'", "handoff failed")
        browser.command("WebDriver:SwitchToParentFrame")
        switch_frame(browser, "viewer")
        browser.until(PLOTS_READY, "viewer failed to render")
        browser.command("WebDriver:SwitchToParentFrame")
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")

    upload(copies[:3], 3)
    choose(2)
    browser.js("""
        const mode = document.querySelector('#observing-mode');
        mode.value='on-off'; mode.dispatchEvent(new Event('change'));
    """)
    review.idle()
    review.click("#disable-tables")
    choose(1)
    review.click("#disable-tables")
    choose(0)
    instrument(browser)
    start(all=True)
    browser.js("""
        const form = document.querySelector('#archive-form');
        const url = form.action + '/automation';
        const body = JSON.stringify(requests.find(r => r.request?.entries).request);
        const headers = {'Content-Type':'application/json', 'X-CSRF-Token': form.dataset.csrf};
        Promise.all([fetch(url, {method:'POST', headers, body}),
            fetch(url, {headers, credentials:'omit'}),
            fetch(url, {method:'POST', headers, credentials:'omit', body})])
            .then(rows => window.duplicateChecks = rows.map(r => r.status));
    """)
    browser.until("return !!window.duplicateChecks", "duplicate or isolation probe pending")
    assert browser.js("return duplicateChecks") == [200, 403, 403]
    if integrated:
        browser.command("WebDriver:SwitchToParentFrame")
        browser.click('[href="#viewer"]')
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")
    browser.js("location.reload()")
    browser.until("return !!document.querySelector('#batch-panel:not([hidden])')", "no progress after refresh")
    finished(3, failed=1)
    assert browser.js("return document.querySelector('.auto-failure').textContent.includes('calibration')")
    assert "ON/OFF · Manual" in browser.js(f"return document.querySelector('{rows[2]}').textContent")
    instrument(browser)
    choose(0)
    start(policy="endpoint")
    finished(1, skipped=2)
    assert browser.js("return !!document.querySelector('#archive-rows .calibration-warning')")
    browser.click("#open-archive")
    browser.until("return !!window.rendered?.['combined-plot']", "missing combined preview")
    state = review.state()
    assert [row["factor"] for row in state["polarizations"].values()] == [4., 5.]
    browser.click("#show-proposals")
    assert browser.js("return document.querySelector('#proposal-info').textContent.includes('Original fit support')")
    browser.click('[data-close="proposals"]')
    if integrated:
        browser.click("#open-viewer")
        viewer()
    browser.click('[data-stage="LHC"]')
    review.wait_scan(0)
    browser.click("#show-proposals")
    assert browser.js("return document.querySelector('#proposal-info').textContent.includes('emission')")
    browser.click('[data-close="proposals"]')
    review.click("#reject")
    state = review.state()
    assert not state["completed"] and not state["export_current"]
    assert len(state["polarizations"]["LHC"]["order"]) == 14
    review.click("#summary-tab")
    browser.until("return rendered['final-plot']?.data?.unit.endsWith('(Jy)')", "missing corrected LHC")
    corrected = browser.js("return rendered['final-plot'].data.traces[0].samples")
    review.click("#confirm")
    browser.until("return !document.querySelector('#download').disabled", "correction not finalized")
    browser.click('[data-stage="LHC"]')
    review.wait_scan(0)
    review.click("#summary-tab")
    review.click("#confirm")
    browser.until("return !document.querySelector('#download').disabled", "repeated confirmation")
    assert review.state()["polarizations"]["LHC"]["factor"] == 4.
    review.click("#download")
    path = wait_for(lambda: next(downloads.glob("*.fits"), None), "missing corrected FITS")
    with fits.open(path) as hdus:
        assert hdus[1].header["CALCOEF1"] == 4.
        np.testing.assert_array_equal(hdus[1].data["Pol 1"], np.asarray(corrected)[::-1].astype(np.float32))
    path.unlink()
    review.click("#back-workspace")
    upload(copies[3:], 5)
    (home / "hold").touch()
    start(all=True, policy="none")
    browser.click("#cancel-batch")
    finished(2, skipped=3, cancelled=2)
    start(all=True, policy="none")
    choose(4)
    browser.click("#remove-archive")
    browser.until("return document.querySelectorAll('#archive-rows tr').length === 4", "removal")
    choose(3)
    browser.click("#reset-reduction")
    browser.click("#confirm-reset")
    finished(2, skipped=3, cancelled=2)
    (home / "hold").unlink()
    browser.click("#download-all")
    browser.until("return document.querySelector('#fits-collection-dialog').open", "missing partial warning")
    browser.click("#confirm-fits-collection")
    archive = wait_for(lambda: next(downloads.glob("*.zip"), None), "ZIP download")
    with ZipFile(archive) as result:
        assert len(result.namelist()) == 3 and result.testzip() is None
    archive.unlink()
    review.idle()
    start(all=True, policy="none")
    finished(1, skipped=3)
    if integrated:
        browser.until("return document.querySelectorAll('#archive-rows input:enabled').length === 4", "products")
        for i in [1, 3]:
            browser.click(rows[i] + " input")
        browser.click("#open-selected")
        viewer()
    for theme in ("light", "dark"):
        if integrated:
            browser.command("WebDriver:SwitchToParentFrame")
        browser.theme(theme)
        if integrated:
            switch_frame(browser, "ssddr")
        browser.until(f"return document.documentElement.dataset.theme === '{theme}'", "missing reducer theme")
        assert browser.js("""
            return ['#open-archive','#auto-selected','#reduce-all'].every(selector => {
                const r = document.querySelector(selector).getBoundingClientRect();
                return r.width > 0 && r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
            });
        """)
        if folder := os.environ.get("SSDDR_SCREENSHOTS"):
            browser.screenshot(Path(folder) / f"{integrated}-{theme}.png")
    choose(0)
    browser.click("#auto-selected")
    assert browser.js("return document.querySelector('#auto-submit').disabled")
    browser.click("#auto-replace")
    browser.js("document.querySelector('#auto-policy').value = 'retain'")
    if folder := os.environ.get("SSDDR_SCREENSHOTS"):
        browser.screenshot(Path(folder) / f"{integrated}-confirmation.png")
    browser.click("#auto-submit")
    browser.until("return !document.querySelector('#auto-dialog').open && "
                  "!document.querySelector('#cancel-batch').hidden", "replacement did not start")
    finished(1, skipped=3)
    browser.click("#open-archive")
    browser.until("return !!window.rendered?.['combined-plot'] && !document.querySelector('#export-view').hidden",
                  "replacement missing")
    result = review.state()["polarizations"]
    assert [result[name]["factor"] for name in ("LHC", "RHC")] == [4., 5.]
    assert len(result["LHC"]["order"]) == 15

    # A new signed browser identity has its own valid CSRF token. It cannot
    # read, repeat or cancel the previous owner's batch, even with its ID.
    address, owner, body = browser.js("""
        return [location.href, document.querySelector('#archive-form').dataset.csrf,
            [...requests].reverse().find(x => x.request?.entries).request];
    """)
    if integrated:
        browser.command("WebDriver:SwitchToParentFrame")
        browser.command("WebDriver:Navigate", url=address)
    browser.command("WebDriver:DeleteAllCookies")
    browser.command("WebDriver:Navigate", url=address)
    browser.js("""
        const form = document.querySelector('#archive-form');
        const url = form.action + '/automation';
        const headers = {'Content-Type':'application/json', 'X-CSRF-Token': form.dataset.csrf};
        const body = JSON.stringify(arguments[0]);
        Promise.all([fetch(url, {headers}).then(r => r.json()),
            fetch(url, {method:'POST', headers, body}), fetch(url, {method:'DELETE', headers, body})])
            .then(([read, post, cancel]) => window.denied = [read.batch, post.status, cancel.status]);
    """, body)
    assert browser.js("return document.querySelector('#archive-form').dataset.csrf") != owner
    browser.until("return !!window.denied", "second signed session pending")
    assert browser.js("return window.denied") == [None, 422, 409]
    if integrated:
        browser.command("WebDriver:Navigate", url=browser.js("return location.origin + '/'"))
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")


def broken_factory(browser, home, downloads, integrated):
    """Only the disposable worker package is damaged. Manual actions stay live."""
    instrument(browser)
    review = ReviewBrowser(browser)
    fs = Path(__file__).resolve().parents[2] / "simpleSingleDishDataReductor/tests/sample_data/g30p398_20160517.tar.bz2"
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(fs))
    review.idle()
    review.click("#disable-tables")
    browser.click("#auto-selected")
    browser.click("#auto-submit")
    browser.until("return !!document.querySelector('.auto-failure')", "expected model error")
    assert "Reinstall" in browser.js("return document.querySelector('.auto-failure').textContent")
    browser.click("#open-archive")
    review.wait_scan(0)
    browser.click('[data-tool="threshold"]')
    browser.until("return !!window.rendered?.amplitude?.yView", "missing amplitude plot")
    x, y = browser.js("""
        const g = rendered.amplitude, rect = g.canvas.getBoundingClientRect();
        return [Math.round(rect.left + (g.left + g.right) / 2), Math.round(rect.top + g.top + 2)];
    """)
    browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport"),
                     dict(type="pointerDown", button=0), dict(type="pointerUp", button=0)])
    browser.until("return !document.querySelector('#apply-threshold').disabled", "threshold not ready")
    review.click("#apply-threshold")
    assert review.reply("threshold_scan")["state"]["polarizations"]["LHC"]["order"]
    print("Manual threshold after model failure", integrated, flush=True)


BROKEN = LAUNCHER.replace('    kwargs["astronomy_dir"]', '''
    import shutil
    package = Path(ssddr.__file__).parents[1]
    copy = scratch / package.name
    shutil.copytree(package, copy)
    (copy / "ssddr/factory/scan_annotator.onnx").write_bytes(b"invalid model")
    os.environ["PYTHONPATH"] = str(scratch)
    kwargs["astronomy_dir"]''')


if __name__ == "__main__":
    main(exercise, launcher_setup=LAUNCHER)
    main(broken_factory, launcher_setup=BROKEN)
