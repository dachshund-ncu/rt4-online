"""Managed A.3 Firefox acceptance. Never operate on a live archive."""

from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from astropy.io import fits

from browser_refresh import run

SAMPLES = sorted((Path(__file__).resolve().parents[1] / "sample_data").glob("*.fits"))
BAND = "109.871+2.114/m_band"


def exercise(browser, url, root, state):
    band = root / BAND
    browser.command("WebDriver:Navigate", url=url)
    browser.click("#add-observations")
    browser.until("return !document.querySelector('#import-picker').disabled", "Picker unavailable")
    paths = [root.parent / name for name in ("a.fits", "renamed.fits", "new.fits", "duplicate.fits")]
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"), text="\n".join(map(str, paths)))
    browser.until("""return document.querySelectorAll('#import-list [data-status="Replacement available"]').length === 2
        && !document.querySelector('#import-replace-all').disabled""", "Replacement review unavailable")
    browser.click("#import-select-replace")
    assert browser.js("return document.querySelectorAll('#import-list input:checked').length") == 2
    browser.click("#import-replace-selected")
    assert "Flagged 1" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-back")
    browser.click("#import-all")
    assert "Observations to import 1" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-back")
    browser.click("#import-replace-all")
    assert "retain each previous" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-back")
    for name, text in (("a.fits", "Matching spectra"), ("renamed.fits", "samples differ")):
        browser.js("""const row = [...document.querySelectorAll('#import-list tbody tr')]
            .find(tr => tr.cells[1].textContent === arguments[0]);
            row.querySelector('button').click();""", name)
        browser.until(f"return document.querySelector('#import-comparison').innerText.includes('{text}')",
                      "Comparison did not match")
        browser.click("#import-detail button")
    browser.click('#import-list tr:has([data-status="Replacement available"]) button:nth-child(2)')
    assert "Observations to replace 1" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-commit")
    browser.until("""return document.querySelectorAll('#import-list [data-status="Replacement available"]').length === 1
        && !document.querySelector('#import-replace-all').disabled""", "Remaining staging lost")
    browser.click("#import-replace-all")
    browser.click("#import-commit")
    browser.until("""return document.querySelectorAll('#import-list tbody tr').length === 2
        && !document.querySelector('#import-all').disabled""", "Additions unavailable")
    browser.click("#import-all")
    browser.click("#import-commit")
    browser.until("return document.querySelector('#import-message').textContent.includes('Imported 1')", "Import failed")
    for name, incoming in zip(("a.fits", "b.fits", "new.fits"), paths[:3], strict=True):
        assert (band / name).read_bytes() == incoming.read_bytes()
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\r\n"
    assert len(list((state / "index.zip.versions").glob("*/*.fits"))) == 2
    print("Individual and bulk replacement, comparison, flag retention and mixed staging passed.")


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        band = root / BAND
        band.mkdir(parents=True)
        for i, name in enumerate(("a.fits", "b.fits")):
            copyfile(SAMPLES[i], band / name)
            with fits.open(SAMPLES[i]) as hdus:
                hdus[0].header["VERSION"] = "A.3"
                if i:
                    hdus[1].data["Pol 1"][100] += 1
                hdus.writeto(tmp / ("renamed.fits" if i else name))
        (band / "flagged_obs.dat").write_bytes(b"a.fits\r\n")
        copyfile(SAMPLES[2], tmp / "new.fits")
        copyfile(SAMPLES[0], tmp / "duplicate.fits")
        run(tmp, root, tmp / "state", check=exercise, interval=0,
            settings="RT4_ARCHIVE_ALLOW_UPLOADS=1\nRT4_ARCHIVE_ALLOW_REPLACEMENTS=1\n")
