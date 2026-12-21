"""Offline managed pilot, including the default union and a two-alias subset."""

from pathlib import Path
from tempfile import TemporaryDirectory

from astropy.io import fits

from browser_archive import switch_frame
from browser_refresh import run
from browser_smoke import PLOTS_READY, SAMPLES


def exercise(browser, url, root, state):
    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        const search = document.querySelector('#archive-search');
        search.value = 'cEpA_hw2';
        search.dispatchEvent(new Event('input'));
    """)
    assert browser.js("return document.querySelectorAll('#archive-aliases :checked').length") == 3
    assert browser.js("return document.querySelector('#archive-dataset').parentNode.hidden")
    assert browser.js("return document.querySelector('#archive-union .archive-count').textContent") == (
        "6 indexed observations before flag filtering · 2 excluded")
    assert browser.js("return document.querySelector('#archive-union .archive-warning').hidden") is False
    provenance = """
        return [...document.querySelectorAll('#archive-union dt')]
            .find(node => node.textContent === 'Filename labels differing from OBJECT')
            ?.nextElementSibling.textContent ?? null;
    """
    assert browser.js(provenance) == "1"
    assert "All aliases (6)" in browser.js("return document.querySelector('#object-filter summary').textContent")
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Union failed")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Missing combined viewer")
    assert browser.js("return document.querySelector('#observation-options').length") == 4
    assert "109.871+2.114" in browser.js("return document.querySelector('#observation-series').textContent")
    assert "K (1), undeclared (3)" in browser.js("return document.querySelector('#dynamic-status').textContent")
    before = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Archive not restored")
    browser.theme("dark")
    browser.command("WebDriver:SetWindowRect", width=390, height=800)
    browser.click("#object-filter summary")
    browser.click("#alias-clear")
    assert browser.js("return document.querySelector('#archive-form button').disabled")
    browser.click("#alias-all")
    assert browser.js("return document.querySelectorAll('#archive-aliases :checked').length") == 3
    assert browser.js("return document.documentElement.scrollWidth <= innerWidth")
    browser.js("""
        const option = [...document.querySelectorAll('#archive-aliases label')]
            .find(node => node.textContent === 'CepA (2)');
        option.querySelector('input').click();
    """)
    assert "4 indexed observations before flag filtering · 1 excluded" in browser.js(
        "return document.querySelector('#archive-union').textContent")
    assert browser.js(provenance) is None
    assert browser.js("return document.querySelector('#viewer-frame').contentDocument.querySelector('#viewer').dataset.datasetUrl") == before
    browser.click("#object-filter summary")
    browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Filtered union failed")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Missing filtered viewer")
    assert browser.js("return document.querySelector('#viewer').dataset.datasetUrl") != before
    assert browser.js("return document.querySelector('#observation-options').length") == 3
    assert "K (1), undeclared (2)" in browser.js("return document.querySelector('#dynamic-status').textContent")
    browser.click("#open-archive-flags")
    browser.until("return document.querySelectorAll('#archive-flags label').length === 4", "Wrong flag scope")
    browser.click("#archive-flags input:checked")
    browser.click("#apply-flags")
    browser.until("return document.getElementById('confirm-flags').open", "No confirmation")
    browser.click("#persist-flags")
    browser.until("return !document.getElementById('confirm-flags').open", "Publication failed")
    assert (root / "109.871+2.114/m_band/flagged_obs.dat").read_bytes() == b"# keep\r\n2.fits\nlegacy\n"
    print("Default and filtered union, alias lookup, narrow viewport and filtered Apply passed.")


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        band = root / "109.871+2.114/m_band"
        (band / "night").mkdir(parents=True)
        for i, label in enumerate(["cepa", "cepa", "CepA", "CepA", "CepA_HW2", "CepA_HW2"]):
            with fits.open(SAMPLES[i % len(SAMPLES)]) as hdus:
                hdus[1].header["OBJECT"] = label
                if i == 5:
                    hdus[1].header["BUNIT"] = "K"
                    hdus[1].header["SRC_RA"] = "22h56m19s"
                    hdus[1].data = hdus[1].data[:1024].copy()
                filename = "legacy_123456.fits" if i == 3 else f"{i}.fits"
                hdus.writeto((band / "night" if i >= 4 else band) / filename)
        (band / "flagged_obs.dat").write_bytes(b"# keep\r\n0.fits\n2.fits\nlegacy\n")
        run(tmp, root, tmp / "state", check=exercise, interval=0)
