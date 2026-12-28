"""Loopback Firefox test with synthetic AVR files and disposable archive."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile, is_zipfile

from waitress import create_server

from browser_archive import check_header, switch_frame
from browser_refresh import browser_session
from browser_smoke import PLOTS_READY, free_port, wait_for
from rt4_online import create_app
from test_archive import pinned_archive
from test_tools import observation


def exercise(browser, url, tmp, downloads, screenshots):
    def screenshot(name):
        browser.command("WebDriver:SwitchToParentFrame")
        check_header(browser)
        if screenshots:
            browser.screenshot(screenshots / name)
        switch_frame(browser, "tools")

    def ready():
        browser.until("return !document.querySelector('#convert').disabled", "Preview failed")

    def converted():
        browser.click("#convert")
        browser.until("return !document.querySelector('#download').hidden", "No download")

    browser.command("WebDriver:Navigate", url=url)
    browser.theme("light")
    browser.click('[href="#tools"]')
    switch_frame(browser, "tools")
    single = tmp / "demo.DAT"
    single.write_bytes(observation())
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#avr-input"), text=str(single))
    ready()
    assert browser.js("return document.querySelector('tbody').innerText.includes('6668.51807')")
    screenshot("preview.png")
    converted()
    browser.click("#download")
    result = downloads / "demo.fits"
    wait_for(lambda: result.exists() and result.stat().st_size >= 43200, "FITS download failed")
    browser.click("#clear")
    browser.drop(single)
    ready()
    browser.click("#clear")
    (tmp / "other").mkdir()
    second = tmp / "other" / single.name
    second.write_bytes(observation("Demo B", "010324"))
    invalid = tmp / "incomplete.DAT"
    invalid.write_bytes(b"???")
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#avr-input"),
                    text="\n".join(map(str, (single, second, invalid))))
    ready()
    converted()
    screenshot("batch.png")
    browser.click("#download")
    bundle = downloads / "avr.zip"
    wait_for(lambda: bundle.exists() and is_zipfile(bundle), "ZIP download failed")
    with ZipFile(bundle) as archive:
        assert archive.namelist() == ["demo.fits", "demo-2.fits", "report.json"]
        assert json.loads(archive.read("report.json"))["failed"] == 1
    browser.click("#clear")
    browser.js("""
        const worker = new DataTransfer();
        const raw = arguments[0];
        for (let i=0; i<100; i++) worker.items.add(new File([raw], 'repeat.DAT'));
        document.querySelector('#drop-zone').dispatchEvent(new DragEvent('drop', {dataTransfer: worker}));
    """, single.read_text())
    ready()
    assert browser.js("return document.querySelectorAll('tbody tr').length") == 40
    browser.click("#next")
    browser.click("#convert")
    browser.until("return document.querySelector('progress').value > 0", "Progress missing")
    browser.click("#clear")
    assert browser.js("return document.querySelector('section').hidden")
    browser.js("""
        const transfer = new DataTransfer();
        const raw = arguments[0];
        for (let i=0; i<1000; i++) transfer.items.add(new File([raw], 'demo-' + i + '.DAT'));
        window.started = window.last = performance.now();
        window.ticks = window.worst = 0;
        window.timer = setInterval(() => {
            const now = performance.now();
            window.worst = Math.max(window.worst, now - window.last);
            window.last = now;
            window.ticks++;
        }, 50);
        document.querySelector('#drop-zone').dispatchEvent(new DragEvent('drop', {dataTransfer: transfer}));
    """, single.read_text())
    wait_for(lambda: browser.js("return !document.querySelector('#convert').disabled"), "No batch preview", 60)
    browser.click("#convert")
    wait_for(lambda: browser.js("return !document.querySelector('#download').hidden"), "No batch result", 120)
    print(browser.js("""
        clearInterval(window.timer);
        return [performance.now() - window.started, window.ticks, window.worst, document.querySelector('#status').textContent];
    """))
    assert browser.js("return document.querySelectorAll('tbody tr').length === 40 && window.ticks > 0")
    browser.click("#clear")
    browser.command("WebDriver:SwitchToParentFrame")
    browser.command("WebDriver:SetWindowRect", width=400, height=800)
    assert browser.js("return document.documentElement.scrollWidth <= innerWidth")
    browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    browser.files(result)
    browser.click("#submit-files")
    browser.until(PLOTS_READY, "Converted FITS did not render")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as work:
        tmp = Path(work)
        downloads = tmp / "downloads"
        downloads.mkdir()
        app = create_app(config={
            **pinned_archive(tmp), "INTEGRATED": True, "SSDDR_CALIBRATION_REFRESH": False,
            "SSDDR_WORKSPACE_DIR": tmp / "work", "SSDDR_CALIBRATION_CACHE_DIR": tmp / "cache",
        })
        port = free_port()
        server = create_server(app, host="127.0.0.1", port=port)
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            with browser_session(tmp, downloads=downloads) as browser:
                exercise(browser, f"http://127.0.0.1:{port}/", tmp, downloads, args.screenshots)
            wait_for(lambda: not app.extensions["resources"].active, "Unreleased reservations")
        finally:
            server.close()
            thread.join(3)
    print("AVR preview, downloads, cancellation and linked viewer plots passed")


if __name__ == "__main__":
    main()
