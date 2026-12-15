"""Verify the archive workspace and the persistent calibration cache using Firefox."""

import json
import sys
from time import time
from urllib.request import urlopen

from browser_smoke import process, wait_for
from browser_ssddr_followups import ReviewBrowser, instrument, throttle_uploads


TRACE_LAUNCHER = """
from pathlib import Path
import sys
from rt4_simple_fits_viewer.ssddr import calibration_tables, cli

attempts, fail = Path(sys.argv.pop(1)), sys.argv.pop(1)
fetch = calibration_tables.fetch_table
def traced(share):
    with attempts.open("a", encoding="ascii") as log:
        log.write(share + "\\n")
    if fail == "yes":
        raise TimeoutError("Simulated calibration source outage")
    return fetch(share)

calibration_tables.fetch_table = traced
cli.main()
"""

M_SHARES = ["1c0e1b6693824e55b4d7", "32f583cc01724a859bbc"]
X_SHARES = ["e496a685c022464a8eb2", "62c8d2e0bbbd4290a39e"]


def exercise_cache_workspace(browser, online, online_url, port, root, archive, second, invalid, screenshots):
    cache = root / "persistent-calibration"
    mband = cache / "CALTAB_M.json"
    xband = cache / "CALTAB_X.json"
    attempts = root / "calibration-attempts.log"

    def server(name, *, fail=False):
        attempts.write_text("", encoding="ascii")
        command = [sys.executable, "-c", TRACE_LAUNCHER, str(attempts), "yes" if fail else "no",
                   *online[1:], "--calibration-cache-dir", str(cache)]
        return process(command, root / f"{name}.log", root)

    def ready():
        try:
            with urlopen(online_url, timeout=1) as response:
                return response.status == 200
        except OSError:
            return False

    def age_m_band():
        saved = json.loads(mband.read_bytes())
        saved["downloaded_at"] = time() - 86401
        mband.write_text(json.dumps(saved), encoding="ascii")

    with server("cold-cache"):
        wait_for(ready, "SSDDR Online did not start", timeout=45)
        wait_for(lambda: mband.is_file() and xband.is_file(), "startup did not cache both live pairs", timeout=75)
        assert attempts.read_text().splitlines() == M_SHARES + X_SHARES
        original_m = mband.read_bytes()
        original_x = xband.read_bytes()
    print("PASS ordinary launcher populated both calibration bands before any browser session")

    with server("fresh-restart", fail=True):
        wait_for(ready, "SSDDR Online did not restart", timeout=45)
        with throttle_uploads(port) as url:
            browser.command("WebDriver:Navigate", url=url)
            instrument(browser)
            review = ReviewBrowser(browser)

            def capture(name):
                if screenshots:
                    browser.screenshot(screenshots / f"cache-workspace-{name}.png")

            def status(name, icon):
                assert browser.js("""
                    const row = document.querySelector('#archive-rows [aria-selected=true]');
                    const glyph = row.cells[1].querySelector('.icon');
                    return row.cells[1].textContent === arguments[0] &&
                        glyph.getAttribute('aria-hidden') === 'true' &&
                        glyph.getBoundingClientRect().width > 0 &&
                        getComputedStyle(glyph).maskImage.includes(arguments[1]);
                """, name, icon)

            def check_transfer(name):
                browser.until("""
                    const bar = document.querySelector('#archive-progress');
                    return bar.getBoundingClientRect().width > 0 && bar.value > 0 && bar.value < 1;
                """, f"{name} upload did not show measured progress")
                capture(f"{name}-transfer")
                browser.until("""
                    const bar = document.querySelector('#archive-progress');
                    return bar.getBoundingClientRect().width > 0 && bar.value === 1 &&
                        document.querySelector('#archive-transfer-stage').textContent.startsWith('Validating archives…');
                """, f"{name} upload did not show validation at 100%")
                capture(f"{name}-validation")
                review.idle()
                assert browser.js("return document.querySelector('#archive-transfer').hidden")

            browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(archive))
            check_transfer("picker")
            status("Not started", "play-solid.svg")
            browser.js("""
                const input = document.createElement('input');
                input.type = 'file'; input.multiple = true; input.id = 'drop-fixture';
                document.body.append(input);
            """)
            browser.command("WebDriver:ElementSendKeys", id=browser.element("#drop-fixture"),
                            text=f"{invalid}\n{second}")
            browser.js("""
                const input = document.querySelector('#drop-fixture');
                const dataTransfer = new DataTransfer();
                for (const file of input.files) dataTransfer.items.add(file);
                document.querySelector('.workspace-panel').dispatchEvent(
                    new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer}));
                input.remove();
            """)
            check_transfer("drop")
            rows = browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(row => row.cells[0].textContent)")
            assert rows == [archive.name, second.name]
            assert browser.js("return document.querySelector('#archive-successes') === null && !document.body.innerText.includes('· Added')")
            assert invalid.name in browser.js("return document.querySelector('#archive-errors').textContent")
            capture("upload-results")

            browser.js("document.querySelector('#archive-rows tr').click()")
            review.click("#open-archive")
            review.wait_scan(0)
            browser.click("#back-workspace")
            status("In progress", "chart-line-solid.svg")
            review.click("#open-archive")
            review.wait_scan(0)
            browser.js("""
                const other = document.querySelector('#bbc-rhc');
                other.value = '2'; other.dispatchEvent(new Event('change'));
            """)
            review.idle()

            for pol in ("LHC", "RHC"):
                review.click("#accept")
                review.click("#summary-tab")
                assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
                assert review.reply("summary")["plots"]["calibrated"]["unit"] == "Jy"
                factor = review.state()["polarizations"][pol]["factor"]
                assert factor and factor != 1
                if pol == "LHC":
                    browser.click('[data-tool="pan"]')
                    before, x, y = browser.js("""
                        const graph = rendered['final-plot'], rect = graph.canvas.getBoundingClientRect();
                        return [graph.range(), Math.round(rect.left + rect.width * .4), Math.round(rect.top + rect.height * .45)];
                    """)
                    cursor = "return getComputedStyle(document.querySelector('#final-plot')).cursor"
                    assert browser.js(cursor) == "crosshair"
                    browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport"), dict(type="pointerDown", button=0)])
                    assert browser.js(cursor) == "crosshair"
                    browser.pointer([dict(type="pointerMove", x=x + 42, y=y + 10, origin="viewport", duration=130)])
                    assert browser.js(cursor) == "crosshair"
                    assert browser.js("return rendered['final-plot'].drag.pan")
                    browser.pointer([dict(type="pointerUp", button=0)])
                    assert browser.js(cursor) == "crosshair"
                    assert browser.js("return rendered['final-plot'].range()") != before
                    assert browser.js("return rendered['final-plot'].markers.length") == 0
                review.click("#confirm")
            browser.click("#back-workspace")
            status("Completed", "check-solid.svg")
            capture("completed")
            assert attempts.read_text() == ""
            assert mband.read_bytes() == original_m and xband.read_bytes() == original_x
    print("PASS fresh restart calibrated both polarizations with zero outbound downloads")
    print("PASS picker and drop progress, validation, rejected file, status icons and Final Spectrum cursor during pan")

    age_m_band()
    with server("due-refresh"):
        wait_for(ready, "service did not start with a due calibration pair")
        wait_for(lambda: json.loads(mband.read_bytes())["downloaded_at"] > time() - 300,
                 "startup did not refresh the due pair", timeout=75)
        assert attempts.read_text().splitlines() == M_SHARES
        assert xband.read_bytes() == original_x
    print("PASS startup refreshed only the due calibration pair")

    age_m_band()
    last_valid = mband.read_bytes()
    with server("failed-refresh", fail=True):
        wait_for(ready, "service did not start before the simulated outage")
        wait_for(lambda: "Simulated calibration source outage" in (root / "failed-refresh.log").read_text(),
                 "background refresh did not attempt the due pair")
        assert attempts.read_text().splitlines() == M_SHARES[:1]
        assert mband.read_bytes() == last_valid and xband.read_bytes() == original_x
        browser.command("WebDriver:Navigate", url=online_url)
        instrument(browser)
        review = ReviewBrowser(browser)
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(archive))
        review.idle()
        review.click("#open-archive")
        review.wait_scan(0)
        review.click("#accept")
        review.click("#summary-tab")
        assert review.reply("summary")["plots"]["calibrated"]["unit"] == "Jy"
        assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
        assert attempts.read_text().splitlines() == M_SHARES[:1]
    print("PASS failed background refresh preserved the last valid pair for browser calibration")
