"""RT4-118 on the public SALSA fixtures, standalone and integrated."""
from pathlib import Path
from zipfile import ZipFile

from astropy.io import fits

from browser_archive import download_result
from browser_smoke import wait_for
from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument

DATA = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests"


def load(browser, paths):
    instrument(browser)
    review = ReviewBrowser(browser)
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text="\n".join(map(str, paths)))
    browser.until(f"return document.querySelectorAll('#archive-rows tr').length === {len(paths)}", "upload")
    review.idle()
    review.click("#disable-all")
    return review


def manual(browser, home, downloads, integrated):
    review = load(browser, [DATA / "data/archives" / f"{name}_20160517.tar.bz2" for name in ("g30p398", "g12p89")])

    browser.click("#needs-review")
    assert browser.js("return !document.querySelector('#empty-review').hidden && document.querySelector('#open-archive').disabled")
    browser.click("#reduce-all")
    assert browser.js("return document.querySelector('#auto-counts').textContent") == "2 to process · 0 skipped"
    browser.key("Escape")
    browser.click("[name=queue-filter][value=all]")
    assert browser.js("return document.querySelector('#batch-panel').hidden")
    if not integrated:
        browser.js("""
            const select = document.querySelector('#theme-select');
            select.value = 'light';
            select.dispatchEvent(new Event('change'));
        """)
        assert browser.js("return document.documentElement.dataset.theme") == "light"

    def progress(label):
        assert browser.js("return document.querySelector('#pair-progress').innerText") == label

    def resume(pol):
        before = review.state()
        review.click("#back-workspace")
        browser.js("location.reload()")
        browser.until("return document.querySelectorAll('#archive-rows tr').length === 2 && !window.requests", "reload")
        instrument(browser)
        assert "Not started" in browser.js("return document.querySelector('#archive-rows tr:last-child').innerText")
        review.click("#open-archive")
        review.wait_scan(2, pol)
        assert review.state()["revision"] == before["revision"]
        assert review.state()["polarizations"] == before["polarizations"]

    review.click("#open-archive")
    for pol in ("LHC", "RHC"):
        review.wait_scan(0, pol)
        progress("Pending · 0 accepted\n0 decided · 15 pending")
        review.click("#accept")
        progress("Pending · 1 accepted\n1 decided · 14 pending")
        review.click("#discard")
        progress("Pending · 1 accepted\n2 decided · 13 pending")
        resume(pol)
        review.select_pair(0)
        review.wait_scan(0, pol)
        review.click("#reject")
        progress("Rejected · 0 accepted\n2 decided · 13 pending")
        review.click("#accept")
        review.click("#next-pending")
        review.wait_scan(2, pol)
        progress("Pending · 1 accepted\n2 decided · 13 pending")
        if pol == "RHC":
            for _ in range(13):
                review.click("#discard")
            assert review.state()["polarizations"][pol]["summary"]
            review.click("#back-workspace")
            browser.js("location.reload()")
            browser.until("return document.querySelectorAll('#archive-rows tr').length === 2 && !window.requests", "reload")
            instrument(browser)
            review.click("#open-archive")
            assert browser.js("return !document.querySelector('#summary-panel').hidden")
        else:
            review.click("#summary-tab")
        assert not review.state()["polarizations"][pol]["confirmed"]
        review.click("#pairs-tab")
        if pol == "LHC":
            review.wait_scan(2, pol)
        else:
            assert browser.js("return document.querySelector('#next-pending').disabled")
            progress("Accepted · 1 accepted\n15 decided · 0 pending")
        review.click("#summary-tab")
        # The final preview can still be loading after the workspace becomes idle.
        browser.until(f"""
            const confirm = document.querySelector('#confirm');
            return document.querySelector('#work-title').textContent === '{pol} · Stack summary' &&
                !document.querySelector('#summary-panel').hidden &&
                confirm.getClientRects().length > 0 && !confirm.disabled;
        """, f"{pol} summary did not become ready for confirmation")
        assert browser.js("return document.querySelector('#confirm').innerText.trim()") == "Confirm " + pol
        review.click("#confirm")
    browser.until("""
        const download = document.querySelector('#download');
        return !document.querySelector('#export-view').hidden &&
            download.getClientRects().length > 0 && !download.disabled;
    """, "FITS download did not become available after confirming RHC")
    path = download_result(browser, downloads)
    with fits.open(path) as product:
        assert product[1].header["TUNIT1"] == product[1].header["TUNIT2"] == "K"
    path.unlink()
    print("S3 passed", integrated)


def mixed(browser, home, downloads, integrated):
    load(browser, [DATA / "sample_data" / f"{name}.tar.bz2"
                   for name in ("fs/cepa_12_20180713", "ps/w49n16ps_20180421", "fs/cepa_8_20190716")])
    browser.click("#reduce-all")
    browser.click("#auto-submit")
    browser.until("return document.querySelector('#batch-current').textContent === 'Review required'", "batch")
    counts = browser.js("return document.querySelector('#batch-counts').textContent")
    assert counts == "Total 3 · Successful 2 · With warnings 0 · Failed 1 · Cancelled 0 · Skipped 0"
    assert browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(r => r.cells[2].innerText)") == [
        "FS · Auto fallback · indeterminate", "ON/OFF · Auto", "FS · Auto"]
    browser.click("#needs-review")
    assert browser.js("return document.querySelectorAll('#archive-rows tr:not([hidden])').length") == 1
    browser.click("#archive-rows tr:not([hidden]) button")
    assert "RHC · BBC 4" in browser.js("return document.querySelector('#issue-title').textContent")
    details = browser.js("return document.querySelector('#issue-details').textContent")
    assert all(f"Scan {i}," in details for i in range(1, 31))
    assert "824.8 K" in details and "858.7 K" in details and "limit 300 K" in details
    browser.click("#issue-dialog button")
    browser.click("#reduce-all")
    assert browser.js("return document.querySelector('#auto-counts').textContent") == "1 to process · 2 skipped"
    browser.key("Escape")
    browser.click("[name=queue-filter][value=all]")
    assert browser.js("return document.querySelectorAll('#archive-rows tr:not([hidden])').length") == 3
    assert browser.js("return document.querySelector('#batch-counts').textContent") == counts
    browser.click("#download-all")
    browser.until("return document.querySelector('#fits-collection-dialog').open", "partial collection")
    browser.click("#confirm-fits-collection")
    archive = downloads / "ssddr-fits.zip"
    wait_for(lambda: archive.is_file() and archive.stat().st_size and not list(downloads.glob("*.part")),
             "Firefox did not finish downloading the FITS collection")
    with ZipFile(archive) as result:
        assert len(result.namelist()) == 2 and result.testzip() is None
    archive.unlink()
    print("S4 passed", integrated)


if __name__ == "__main__":
    main(manual)
    main(mixed)
