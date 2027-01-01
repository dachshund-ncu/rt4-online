"""Return from a rotated viewer to the original reduction in a disposable pilot."""

import argparse
from pathlib import Path

from browser_archive import OBSERVE, capture, download_result, laptop, switch_frame
from browser_smoke import PLOTS_READY
from browser_ssddr_controls import main
from browser_ssddr_decisions import load


def exercise(browser, home, downloads, integrated):
    if not integrated:
        return
    js, click = browser.js, browser.click

    def parent():
        browser.command("WebDriver:SwitchToParentFrame")

    parent()
    laptop(browser)
    browser.theme("dark")
    switch_frame(browser, "ssddr")
    review = load(browser, [args.raw / (name + "_20160517.tar.bz2") for name in ("g30p398", "g12p89")])
    review.click("#open-archive")
    review.wait_scan(0)
    review.click("#accept")
    review.click("#discard")
    review.wait_scan(2)
    decisions = review.state()["polarizations"]
    review.click("#back-workspace")
    review.click("#open-archive")
    review.wait_scan(2)
    assert review.state()["polarizations"] == decisions
    for pol in ("LHC", "RHC"):
        if pol == "RHC":
            review.wait_scan(0, pol)
            review.click("#accept")
        review.click("#summary-tab")
        browser.until(f"""
            const confirm = document.querySelector('#confirm');
            return document.querySelector('#work-title').textContent === '{pol} · Stack summary' &&
                confirm.getClientRects().length && !confirm.disabled;
        """, "No confirmed preview")
        review.click("#confirm")
    browser.until("return !document.querySelector('#open-viewer').hidden && !document.querySelector('#download').disabled",
                  "No product")
    original = download_result(browser, downloads)
    reference = review.state()
    archived = home.parent / "live/30.400-0.296/m_band" / original.name
    click("#open-viewer")
    browser.until("return parent.location.hash === '#viewer'", "No viewer")
    parent()
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "No plots")
    click("#rotate-toggle")
    click("#rotate-plus")
    browser.until("return document.querySelector('#rotation-count').textContent === '1 unsaved'", "No rotation")
    parent()
    capture(browser, args.screenshots, "viewer")
    # Leave SSDDR pointing at a different observation. The generic tab is insufficient.
    click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    review.click("#back-workspace")
    click("#archive-rows tr:nth-child(2) td:nth-child(2)")
    js("window.requests.length = 0")
    parent()
    click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    click("#back-source-fits")
    browser.until("return parent.location.hash === '#ssddr'", "Return failed")
    parent()
    switch_frame(browser, "ssddr")
    browser.until("return !document.querySelector('#export-view').hidden && !document.querySelector('#archive-product').disabled",
                  "Final spectra missing")
    assert review.state()["id"] == reference["id"]
    assert review.state()["revision"] == reference["revision"]
    assert js("return requests.every(r => !/\\/(export|archive|fits)(\\/|$)/.test(r.url))")
    assert not archived.exists()
    click("#archive-product")
    browser.until("return parent.location.hash === '#archive'", "No staging")
    parent()
    browser.until("return !!document.querySelector('#import-groups input[data-group]')", "Review missing")
    js("""
        const input = document.querySelector('#import-groups input[data-group]');
        input.value = '30.400-0.296';
        input.dispatchEvent(new Event('input'));
    """)
    click("#import-check")
    browser.until("return !!document.querySelector('#import-groups [type=checkbox]:enabled')", "No valid destination")
    click("#import-groups [type=checkbox]")
    click("#import-all")
    assert original.name in js("return document.querySelector('#import-confirm').innerText")
    assert not archived.exists()
    click("#import-commit")
    browser.until("return document.querySelector('#import-message').textContent.includes('Imported 1')", "No import")
    assert archived.read_bytes() == original.read_bytes()
    click("#import-cancel")
    click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    js("""
        const form = document.querySelector('#archive-form');
        fetch(form.action + '/' + arguments[0] + '/reset', {method:'POST',
            headers:{'X-CSRF-Token':form.dataset.csrf,'Content-Type':'application/json'},
            body:JSON.stringify({revision:arguments[1]})}).then(r => window.resetDone = r.ok);
    """, reference["id"], reference["revision"])
    browser.until("return window.resetDone", "Concurrent reset failed")
    parent()
    browser.theme("light")
    click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    click("#back-source-fits")
    browser.until("return document.querySelector('#workspace-action').textContent.includes('Verify the original')",
                  "No stale reference feedback")
    assert js("return parent.location.hash === '#viewer'")
    parent()
    capture(browser, args.screenshots, "expired")
    assert archived.read_bytes() == original.read_bytes()
    switch_frame(browser, "viewer")
    print("Source identity, explicit import, unchanged original bytes and stale return passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True, help="SALSA tests/data/archives directory")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    launcher = OBSERVE.replace("del sys.argv[:2]", "del sys.argv[:2]\nif '--integrated' in sys.argv: sys.argv.append('--allow-uploads')")
    main(exercise, launcher_setup=launcher)
