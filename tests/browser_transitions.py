"""Automatic registry refresh in a managed offline Firefox pilot with disposable files."""

from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import yaml

from browser_archive import compare_session, switch_frame
from browser_refresh import run
from browser_smoke import PLOTS_READY, wait_for
from rt4_online.archive_pilot import dataset_id
from rt4_online.transitions import load_registry
from test_archive_live import document
from test_viewer import SAMPLES, amended
from test_transitions import SETTINGS, X, X_CARDS, X_KEY


def exercise(browser, url, root, state):
    index = state / "index.zip"
    config = root.parent / "configs/transitions.yaml"
    original = config.read_text()
    before = index.read_bytes()
    browser.command("WebDriver:Navigate", url=url)
    browser.click("#add-observations")
    browser.until("return !document.querySelector('#import-picker').disabled", "Cannot start upload")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#import-picker"),
                    text=str(root.parent / "incoming.fits"))
    browser.until("""return document.querySelector('#import-list [data-status]')?.textContent
                    .includes('outside configured ranges')""", "No reason in review")
    browser.click("#import-list tbody button")
    assert "FREQ" in browser.js("return document.querySelector('#import-blockers').textContent")
    assert browser.js("return !!document.querySelector('#import-warnings').textContent")
    browser.click("#import-detail button")
    config.write_text("'CH3OH 12178': {sub_cat: /unsafe, frequency_range: []}")
    wait_for(lambda: "sub_cat" in (state / "refresh.log").read_text(), "Missing configuration diagnostic", timeout=30)
    assert index.read_bytes() == before
    shared = load_registry().document()
    shared[X]["sub_cat"] = "m_band"
    config.write_text(yaml.safe_dump(shared))
    wait_for(lambda: X_KEY in document(index)["datasets"], "Missing newly admitted dataset", timeout=30)
    assert not document(index)["stats"]["scanned"]
    browser.click("#import-refresh")
    browser.until("""return !!document.querySelector('#import-list [data-status="Ready"]')""", "Review stale")
    review = browser.js("return document.querySelector('#import-list tbody tr').innerText")
    assert X in review and "Original MOLECULE: UNKNOWN" in review
    browser.click("#import-list tbody button")
    assert "Historical MOLECULE" in browser.js("return document.querySelector('#import-warnings').textContent")
    browser.click("#import-detail button")
    browser.click("#import-cancel")

    def catalogue():
        browser.js("window.previous = document.querySelector('#archive')")
        browser.click('[href="#archive"]')
        browser.until("""return !window.previous.isConnected && !document.querySelector('#archive').inert""",
                      "Catalogue refresh failed")

    catalogue()
    assert browser.js("return document.querySelectorAll('#archive fieldset label').length") == 1
    assert browser.js("return document.querySelectorAll('#archive-bands button').length") == 1
    assert browser.js("return document.querySelector('#archive-dataset').options.length") == 2
    browser.click("#archive-dataset option:nth-child(2)")
    assert browser.js("return document.querySelector('[name=dataset_id]').value") == dataset_id("cepa", "CH3OH 6668")
    browser.js("""
        const search = document.querySelector('#archive-search');
        search.value = arguments[0]; search.dispatchEvent(new Event('input'));
    """, X)
    for _ in range(2):
        assert browser.js("return document.querySelector('[name=dataset_id]').value") == X_KEY
        assert browser.js("return document.querySelector('#archive-search').value") == X
        assert "12178595000 Hz" in browser.js("return document.querySelector('article:not([hidden])').textContent")
        catalogue()
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "No viewer")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "No plot")
    rows = document(index, "datasets/" + X_KEY)["observations"]
    assert len(rows) == 1
    config.write_text(original)
    wait_for(lambda: X_KEY not in document(index)["datasets"], "Removed dataset remained eligible", timeout=30)
    compare_session(browser, url.rstrip("/"), rows, root)
    browser.command("WebDriver:SwitchToParentFrame")
    catalogue()
    assert browser.js("return document.querySelector('#archive-dataset').parentNode.hidden")
    assert X_KEY not in browser.js("return document.querySelector('#archive').innerHTML")
    print("Registry error retained ZIP, automatic retry, shared-band selector and old session passed.")


def check_settings(browser, url, root, state):
    browser.command("WebDriver:Navigate", url=url)
    browser.until("return document.querySelectorAll('#archive-bands button').length === 16", "Missing bands")
    for width in (1440, 390):
        browser.command("WebDriver:SetWindowRect", width=width, height=950)
        assert browser.js("""
            const tabs = document.querySelector('#archive-bands');
            return tabs.scrollWidth <= tabs.parentNode.clientWidth &&
                [...tabs.children].every(tab => tab.offsetHeight < 60);
        """)
        for _, label, folder, _, hz, _ in SETTINGS:
            tab = {"m_band": "M", "x_band": "X", "k_band": "K"}.get(folder, folder)
            browser.click("#band-" + tab)
            assert browser.js("return document.querySelector('[name=dataset_id]').value") == dataset_id("cepa", label)
            summary = browser.js("return document.querySelector('article:not([hidden])').innerText")
            assert label in summary and f"{hz} Hz" in summary
            scope = browser.js("return document.querySelector('#selection-scope').innerText")
            assert f" · {tab} · {label} · " in scope and str(hz) in scope
            assert "Molecule\n" + label.split()[0] + "\n" in summary
    print("All 16 tabs, labels, molecule summaries and selections passed at both widths.")


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        band = root / "109.871+2.114/m_band"
        band.mkdir(parents=True)
        copyfile(SAMPLES[0], band / "a.fits")
        amended(band, "x.fits", **X_CARDS)
        date = "2020-05-01T10:00:00"
        amended(tmp, "incoming.fits", **(X_CARDS | {"DATE-OBS": date, "TIME": date, "MOLECULE": "UNKNOWN"}))
        data = load_registry().document()
        del data[X]
        (tmp / "configs").mkdir()
        (tmp / "configs/transitions.yaml").write_text(yaml.safe_dump(data))
        run(tmp, root, tmp / "state", check=exercise, interval=2, settings="RT4_ARCHIVE_ALLOW_UPLOADS=1\n")

    with TemporaryDirectory() as work:
        tmp = Path(work)
        root = tmp / "copy"
        for _, label, folder, _, hz, _ in SETTINGS:
            band = root / "109.871+2.114" / folder
            band.mkdir(parents=True)
            amended(band, "a.fits", MOLECULE=label, FREQ=hz, RESTFRQ=hz)
        run(tmp, root, tmp / "state", check=check_settings)
