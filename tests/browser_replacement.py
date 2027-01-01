"""Managed A.3 Firefox acceptance. Never operate on a live archive."""

import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from astropy.io import fits

from browser_archive import capture, laptop
from browser_refresh import run

SAMPLES = sorted((Path(__file__).resolve().parents[1] / "sample_data").glob("*.fits"))
BAND = "109.871+2.114/m_band"


def exercise(browser, url, root, state):
    band = root / BAND
    browser.command("WebDriver:Navigate", url=url)
    laptop(browser)
    browser.theme("dark")
    before = {p.name: p.read_bytes() for p in band.iterdir()}
    browser.js("""
        const send = window.fetch;
        window.submitted = [];
        window.fetch = async (url, options) => {
            if (String(url).endsWith('/confirm')) {
                const {confirm, selected, revision} = JSON.parse(options.body);
                submitted.push([confirm, selected.map(id => reviewed.rows.find(r => r.id === id).path).sort(),
                    revision === reviewed.revision]);
            }
            const result = await send(url, options);
            if (String(url).includes('/imports/batch-') && options?.method === 'GET') {
                const data = await result.clone().json();
                if (data.rows) {
                    window.reviewed = data;
                    window.invalidate = () => send(url, options).then(r => window.stale = r.ok);
                }
            }
            return result;
        };
    """)
    browser.click("#add-observations")
    browser.until("return !document.querySelector('#import-picker').disabled", "Picker unavailable")
    paths = [root.parent / name for name in ("a.fits", "renamed.fits", "new.fits", "duplicate.fits")]
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"), text="\n".join(map(str, paths)))
    browser.until("""return document.querySelectorAll('#import-list [data-status="Replacement available"]').length === 2
        && !document.querySelector('#import-replace-all').disabled""", "Replacement review unavailable")
    assert browser.js("""
        return document.querySelector('#import-list tr:has([data-status="Duplicate"]) input').disabled &&
            document.querySelector('#import-all').textContent === 'Add all new (1)' &&
            document.querySelector('#import-replace-all').textContent === 'Replace all (2)' &&
            document.querySelector('#import-chosen').disabled && document.querySelector('#import-replace-selected').disabled;
    """)
    browser.click("#import-select-replace")
    assert browser.js("return document.querySelectorAll('#import-list input:checked').length") == 2
    browser.click("#import-select")
    assert browser.js("""
        return document.querySelector('#import-chosen').textContent === 'Add selected (1)' &&
            document.querySelector('#import-replace-selected').textContent === 'Replace selected (2)';
    """)
    capture(browser, args.screenshots, "mixed")
    browser.click("#import-replace-selected")
    assert browser.js("""
        const lines = [...document.querySelectorAll('#import-confirm li')].map(li => li.textContent);
        return lines.length === 2 && lines.some(s => s.includes('/b.fits') && s.includes('Incoming · renamed.fits')) &&
            lines.some(s => s.includes('/a.fits') && s.includes('Incoming · a.fits')) &&
            document.activeElement.id === 'import-back' && document.querySelector('#import-commit').textContent.endsWith('(2)');
    """)
    capture(browser, args.screenshots, "confirm")
    assert "Flagged 1" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-back")
    browser.click("#import-chosen")
    assert browser.js("return document.querySelectorAll('#import-confirm li').length === 1 && document.querySelector('#import-confirm li').textContent.includes('new.fits')")
    browser.key("Escape")
    assert browser.js("return !document.querySelector('#import-confirm').open && !submitted.length")
    browser.click("#import-all")
    assert "Observations to import 1" in browser.js("return document.querySelector('#import-confirm').innerText")
    browser.click("#import-back")
    # Invalidate each review server-side to inspect the exact requests without publishing.
    for action, operation, targets in (
        ("replace-all", "replace", ["a.fits", "renamed.fits"]),
        ("chosen", "import", ["new.fits"]),
        ("replace-selected", "replace", ["a.fits", "renamed.fits"]),
    ):
        browser.click("#import-select")
        browser.click("#import-select-replace")
        browser.js("""
            const filter = document.querySelector('#import-filter');
            filter.value = 'Duplicate';
            filter.dispatchEvent(new Event('change'));
        """)
        assert browser.js("return document.querySelectorAll('#import-list tbody tr').length") == 1
        browser.click("#import-" + action)
        assert browser.js("return document.querySelectorAll('#import-confirm li').length") == len(targets)
        if operation == "replace":
            assert "retain each previous" in browser.js("return document.querySelector('#import-confirm').innerText")
        browser.js("window.stale = false; invalidate()")
        browser.until("return window.stale", "Review revision did not change")
        browser.click("#import-commit")
        browser.until("""return !!document.querySelector('#import-error').textContent &&
            !document.querySelector('#import-refresh').disabled""", "Stale review was not rejected")
        assert browser.js("return document.querySelector('#import-replace-all').disabled")
        assert browser.js("return submitted.splice(0)") == [[operation, targets, True]]
        assert {p.name: p.read_bytes() for p in band.iterdir()} == before
        browser.click("#import-refresh")
        browser.until("return !document.querySelector('#import-replace-all').disabled", "Retry not available")
    browser.js("""
        const filter = document.querySelector('#import-filter');
        filter.value = '';
        filter.dispatchEvent(new Event('change'));
    """)
    browser.theme("light")
    for name, text in (("a.fits", "Matching spectra"), ("renamed.fits", "samples differ")):
        browser.js("""const row = [...document.querySelectorAll('#import-list tbody tr')]
            .find(tr => tr.cells[1].textContent === arguments[0]);
            row.querySelector('button').click();""", name)
        browser.until(f"return document.querySelector('#import-comparison').innerText.includes('{text}')",
                      "Comparison did not match")
        browser.click("#import-detail button")
    browser.click('#import-list tr:has([data-status="Replacement available"]) button:nth-child(2)')
    first = browser.js("return document.querySelector('#import-confirm li').textContent.includes('renamed.fits')")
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
    order = ["renamed.fits", "a.fits"] if first else ["a.fits", "renamed.fits"]
    assert browser.js("return submitted") == [
        ["replace", [order[0]], True], ["replace", [order[1]], True], ["import", ["new.fits"], True]]
    for name, incoming in zip(("a.fits", "b.fits", "new.fits"), paths[:3], strict=True):
        assert (band / name).read_bytes() == incoming.read_bytes()
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\r\n"
    assert sorted(p.read_bytes() for p in (state / "index.zip.versions").glob("*/*.fits")) == sorted([before["a.fits"], before["b.fits"]])
    print("Individual and bulk replacement, comparison, flag retention and mixed staging passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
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
