"""Managed loopback Firefox acceptance. Only copies of genuine observations are mutated."""

import argparse
import base64
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from browser_archive import switch_frame
from browser_flags import changed
from browser_refresh import BAND, SNAPSHOT, prepare, run
from browser_smoke import PLOTS_READY


def exercise(browser, url, root, state):
    key, size = prepare(browser, url)
    saved = browser.js(SNAPSHOT)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Catalogue unavailable")
    band = root / BAND
    incoming = sorted(root.parent.glob("g24p461*.fits"))
    duplicate = next(band.glob("*.fits"))
    bad = root.parent / "invalid.fits"
    bad.write_bytes(b"Invalid")
    original = {p.name: p.read_bytes() for p in band.iterdir()}

    def choose(*files):
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"),
                        text="\n".join(map(str, files)))

    def wait(n):
        browser.until(f"""
            return !document.querySelector('#import-picker').disabled &&
                document.querySelectorAll('#import-list tbody tr').length === {n};
        """, "Review unavailable")

    browser.click("#add-observations")
    wait(0)
    assert browser.js("return document.querySelector('#archive-import').dataset.limit") == "120"
    browser.js("""
        const overLimit = new DataTransfer();
        for (let i = 0; i < 121; i++) overLimit.items.add(new File(['x'], i + '.fits'));
        document.querySelector('#import-drop').dispatchEvent(
            new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: overLimit}));
    """)
    assert "up to 120" in browser.js("return document.querySelector('#import-error').textContent")
    wait(0)
    browser.js("""
        const meter = document.querySelector('#import-progress');
        const monitor = new MutationObserver(() => {
            if (!meter.value || meter.value === meter.max) return;
            monitor.disconnect();
            window.progressBeforeCancel = document.querySelector('#import-transfer').textContent;
            document.querySelector('#import-cancel').click();
        });
        monitor.observe(meter, {attributes: true});
    """)
    choose(*sorted(band.glob("*.fits")))
    browser.until("return !document.querySelector('#archive-import').open", "Cancellation failed")
    progress = browser.js("return window.progressBeforeCancel")
    assert " B transferred" in progress and "validated" in progress
    assert original == {p.name: p.read_bytes() for p in band.iterdir()}
    browser.click("#add-observations")
    wait(0)
    choose(incoming[0], duplicate)
    wait(2)
    choose(bad)
    wait(3)
    browser.js("""
        const transfer = new DataTransfer();
        transfer.items.add(new File([Uint8Array.from(atob(arguments[1]), c => c.charCodeAt(0))], arguments[0]));
        document.querySelector('#import-drop').dispatchEvent(
            new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    """, incoming[1].name, base64.b64encode(incoming[1].read_bytes()).decode())
    wait(4)
    assert sorted(browser.js("return [...document.querySelectorAll('[data-status]')].map(e=>e.dataset.status)")) == [
        "Duplicate", "Invalid", "Ready", "Ready"]
    browser.click('#import-list tr:has([data-status="Ready"]) button')
    browser.until("return document.querySelector('#import-detail pre').textContent.includes('RESTFRQ')",
                  "Full FITS metadata unavailable")
    browser.click("#import-detail button")
    browser.theme("light")
    browser.js("""
        const f = document.querySelector('#import-filter');
        f.value = 'Invalid';
        f.dispatchEvent(new Event('change'));
    """)
    assert browser.js("return document.querySelectorAll('#import-list tbody tr').length") == 1
    browser.click("#import-list button:last-child")
    wait(3)
    browser.click("#import-select")
    assert browser.js("return document.querySelectorAll('#import-list input:checked').length") == 2
    browser.click("#import-clear")
    browser.click("#import-all")
    assert "g24p461" in browser.js("return document.querySelector('#import-confirm').textContent")
    browser.click("#import-back")
    assert original == {p.name: p.read_bytes() for p in band.iterdir()}
    browser.click("#import-select")
    browser.click("#import-chosen")
    browser.click("#import-commit")
    browser.until("return document.querySelector('#import-message').textContent.includes('Imported 2')",
                  "Publication failed")
    browser.click("#import-cancel")
    browser.until(f"""
        const a = document.querySelector('#archive');
        return !a.inert && a.querySelector('#archive-search').value === 'g24p461' &&
            a.querySelector('[name=dataset_id]').value === '{key}' &&
            a.querySelector('#archive-bands [aria-selected=true]').dataset.band === 'M' &&
            a.querySelector('article:not([hidden])').textContent.includes('{size + 2} indexed observations');
    """, "Catalogue or search changed")
    assert {p.name: p.read_bytes() for p in band.iterdir()} == original | {p.name: p.read_bytes() for p in incoming}
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Workspace missing")
    assert saved == browser.js(SNAPSHOT)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Refresh unavailable")
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Open failed")
    switch_frame(browser, "viewer")
    changed(browser, size + 2)
    assert "imported=2" in (state / "rt4fv.log").read_text()
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Archive not ready")
    browser.click("#add-observations")
    wait(0)
    files = sorted((Path(__file__).resolve().parents[1] / "sample_data").glob("*.fits"))
    flags = root.parent / "flagged_obs.dat"
    flags.write_bytes(b"bad\x00record")
    choose(flags)
    browser.until("""return !document.querySelector('#import-picker').disabled &&
        document.querySelector('#import-flags').textContent.includes('control characters')""",
        "Invalid list was not identified")
    browser.click("#import-flags button")
    browser.until("return document.querySelector('#import-flags').hidden", "List was not removed")
    wait(0)
    flags.write_bytes(f"old/{files[0].name}\r\nmissing.fits\r\n".encode())
    choose(*files, flags)
    wait(len(files))
    assert browser.js("return document.querySelector('#import-groups [data-group]').value") == ""
    check = "#import-groups [type=checkbox]"
    assert browser.js("return document.querySelector(arguments[0]).disabled", check)
    for name in (Path(BAND).parts[0], "109.871+2.114"):
        browser.js("""
            const input = document.querySelector('#import-groups [data-group]');
            input.value = arguments[0];
            input.dispatchEvent(new Event('input'));
        """, name)
        browser.click("#import-check")
        wait(len(files))
        assert browser.js("return document.querySelector(arguments[0]).disabled", check) == (name == Path(BAND).parts[0])
    browser.click(check)
    expected = "109.871+2.114/m_band · Records 2 · Matched observations 1 · Unmatched records 1 · Active observations 4"
    assert expected in browser.js("return document.querySelector('#import-flags').textContent")
    browser.click("#import-chosen")
    assert expected in browser.js("return document.querySelector('#import-flag-summary').textContent")
    browser.click("#import-commit")
    browser.until("return document.querySelector('#import-message').textContent.includes('Imported 5')",
                  "New source could not be published")
    assert all((root / "109.871+2.114/m_band" / file.name).read_bytes() == file.read_bytes() for file in files)
    assert (root / "109.871+2.114/m_band/flagged_obs.dat").read_bytes() == flags.read_bytes()
    print("Firefox passed flag review, picker, drop, review, cancellation, confirmation, catalogue, both active sessions "
          "and new source naming")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        (root / BAND).mkdir(parents=True)
        for i, path in enumerate(sorted((args.archive / BAND).glob("g24p461*.fits"))):
            copyfile(path, (tmp if i in (30, 31) else root / BAND) / path.name)
        run(tmp, root, tmp / "state", check=exercise, interval=3600,
            settings="RT4_ARCHIVE_ALLOW_UPLOADS=1\nRT4_ARCHIVE_MAX_UPLOAD_FILES=120\n")
