"""Firefox rotation smoke and comparison with a viewer without rotation."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from browser_smoke import Browser, PLOTS_READY, SAMPLES, free_port, process, wait_for


def verify(browser, count, screenshot, downloads):
    js = browser.js
    js("""
        window.mapPlot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
        window.selectPol = pol => {
            const select = document.querySelector('#polarization');
            select.value = pol;
            select.dispatchEvent(new Event('change'));
        };
        window.metric = () => performance.getEntriesByType('resource').reduce((n,e) => n+e.encodedBodySize, 0);
        window.samples = pol => Array.from(mapPlot.data.samples.row(pol, 0));
        window.redraw = () => {
            const t = performance.now();
            mapPlot.frame.draw();
            return performance.now() - t;
        };
    """)
    assert js("return mapPlot.data.observation_ids.length") == count
    print("open ms, encoded bytes, draw ms", js("return [performance.now(),metric(),redraw()]"), flush=True)
    if not js("return !!document.querySelector('#rotate-toggle')"):
        return
    browser.click("#rotate-toggle")
    original = js("return samples('LHC')")
    assert original[24] != 0
    js("""
        window.finished = () => !document.querySelector('#rotate-summary').textContent.includes('Pending');
        window.start = () => { window.t = performance.now(); window.bytes = metric(); };
        window.done = () => [performance.now()-t,metric()-bytes,redraw()];
        window.button = key => document.getElementById('rotate-' + key);
        window.tap = key => button(key).click();
        window.turn = key => {
            start();
            const observer = new MutationObserver(() => {
                if (finished()) {
                    observer.disconnect();
                    requestAnimationFrame(() => {window.measure = done();});
                }
            });
            window.measure = null;
            observer.observe(button('summary'), {childList:true});
            tap(key);
        };
        turn('plus');
    """)
    print("single ms, bytes, draw ms", browser.until("return window.measure", "Single rotation"), flush=True)
    assert js("return samples('LHC')") == original[1:] + original[:1], js("return button('result').textContent")
    js("selectPol('V')")
    browser.choose_observation(2)
    assert js("return button('undo').disabled && !button('undo_all').disabled")
    js("selectPol('LHC')")
    browser.choose_observation(1)
    assert js("return samples('LHC')[23]") == original[24]
    assert js("return button('undo').title.includes('Epoch 1 · Last +1 ch · LHC + RHC')")
    browser.screenshot(screenshot)
    js("button('step').value = 8195; tap('both'); selectPol('V'); tap('undo')")
    browser.until("return finished() && button('undo_all').disabled", "Undo after changing tools")
    assert js("return samples('LHC')") == original
    js("tap('both'); button('step').value = 1; tap('plus')")
    browser.until("return finished()", "Restore first rotation")

    js("tap('minus'); for(let i=0;i<6;i++) {tap('plus'); tap('minus');}")
    browser.until("return finished()", "Rapid consecutive rotations")
    assert js("return samples('LHC')") == original
    js("tap('both'); selectPol('I'); tap('plus')")
    browser.until("return finished() && !button('recalculate').disabled", "Independent Stokes edit")
    assert js("return button('save').disabled && button('export').disabled")
    assert js("return samples('LHC')") == original
    shifted = js("return samples('I')")
    browser.command("WebDriver:Refresh")
    browser.until(PLOTS_READY, "Session reload")
    assert js("return Array.from(document.querySelector('#dynamic-spectrum-chart').scientificPlot.data.samples.row('I',0))") == shifted
    js("""
        window.mapPlot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
        window.button = key => document.getElementById('rotate-' + key);
        window.tap = key => button(key).click();
        window.finished = () => !button('summary').textContent.includes('Pending');
        if (!button('toggle').matches('[aria-expanded=true]')) tap('toggle');
        tap('undo');
    """)
    browser.until("return finished() && button('recalculate').disabled", "Undo after reload")
    js("""
        if (!button('both').checked) tap('both');
        tap('range');
        button('last').value = arguments[0];
        performance.clearResourceTimings();
        window.started = performance.now();
        tap('plus');
    """, count)
    browser.until("return finished()", "Range rotation")
    print("range ms, bytes", js("""return [performance.now()-started,
        performance.getEntriesByType('resource').reduce((n,e)=>n+e.encodedBodySize,0)]"""), flush=True)
    assert js("return document.querySelector('#rotation-count').textContent") == f"{count} unsaved"
    if count <= 10:
        browser.click("#rotate-export")
        wait_for(lambda: (downloads / "rotated.zip").is_file(), "FITS ZIP")
        browser.until("return finished()", "Export")
    js("tap('range')")
    assert js("return !button('undo_all').disabled && !button('undo').disabled")
    js("window.confirm = text => {window.question = text; return false;}; tap('undo_all')")
    assert js("return question.includes(arguments[0] + ' observations') && !button('undo').disabled", count)
    browser.choose_observation(2)
    js("tap('undo')")
    browser.until("return finished() && button('undo').disabled", "Undo only the active range member")
    assert js("return !button('undo_all').disabled && mapPlot.data.samples.at('LHC',0,23)") == original[24]
    assert js("return button('first').value === '2' && button('last').value === '2'")
    js("window.confirm = () => true; tap('undo_all')")
    browser.until("return finished() && button('undo_all').disabled", "Undo outside selection")
    browser.choose_observation(1)
    assert js("return Array.from(mapPlot.data.samples.row('LHC',0))") == original
    js("tap('plus')")
    browser.until("return finished()", "Single edit before saving")
    js("""
        window.confirm = text => {window.question = text; return false;};
        tap('save');
    """)
    assert js("return question.includes('Save 1 edited') && !button('save').disabled")
    js("window.confirm = () => true; tap('save')")
    browser.until("return finished() && button('save').disabled && !button('export').disabled", "Session save")
    assert js("return mapPlot.data.samples.at('LHC',0,23)") == 0
    assert js("return mapPlot.data.samples.at('LHC',0,24)") == original[25]
    assert js("return button('undo').disabled && button('summary').textContent.includes('Base Session save')")
    js("button('step').value = 3; tap('plus')")
    browser.until("return finished() && !button('undo').disabled", "Post-save shift")
    js("tap('undo')")
    browser.until("return finished() && button('undo_all').disabled", "Stop at session save")
    assert js("return mapPlot.data.samples.at('LHC',0,23)") == 0
    assert js("return mapPlot.data.samples.at('LHC',0,24)") == original[25]
    browser.click("#rotate-export")
    wait_for(lambda: (downloads / "rotated.fits").is_file(), "Single verified product")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dpr", type=float, default=1)
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    args = parser.parse_args()
    port, remote = free_port(), free_port()
    url = f"http://127.0.0.1:{port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile = root / "profile"
        profile.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {remote});
user_pref("layout.css.devPixelsPerPx", "{args.dpr}");
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(work)});
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/zip,application/fits");
""")
        paths = [str(copyfile(SAMPLES[i % len(SAMPLES)], root / f"epoch-{i:04d}.fits"))
                 for i in range(args.count)]

        def connect():
            try:
                with urlopen(url + "static/scripts/viewer.js", timeout=0.5):
                    return socket.create_connection(("127.0.0.1", remote), timeout=0.5)
            except OSError:
                return None

        with process([str(args.launcher.absolute()), "--no-browser", "--port", str(port), *paths], root / "server", root),              process(["firefox", "--headless", "--no-remote", "--profile", str(profile), "--marionette", "about:blank"],
                     root / "firefox", root), wait_for(connect, "Firefox startup") as channel:
            channel.settimeout(120)
            browser = Browser(channel)
            browser.command("WebDriver:SetWindowRect", width=1600, height=1050)
            browser.command("WebDriver:Navigate", url=url)
            browser.until(PLOTS_READY, "Dynamic viewer startup")
            verify(browser, args.count, args.screenshot, root)
            for width, height in ((1366, 768), (1920, 1080), (2560, 1440)):
                chrome = browser.js("return [outerWidth-innerWidth,outerHeight-innerHeight]")
                browser.command("WebDriver:SetWindowRect", width=round(width/args.dpr) + chrome[0],
                                height=round(height/args.dpr) + chrome[1])
                geometry = browser.js("""
                    const panel = document.getElementById('rotation');
                    const chart = document.getElementById('dynamic-spectrum-chart');
                    return [innerWidth, innerHeight, devicePixelRatio,
                        panel.scrollWidth - panel.clientWidth, panel.clientHeight, chart.clientHeight];
                """)
                print("layout", geometry)
                assert geometry[3] <= 1 and min(geometry[4:]) > 0
            browser.command("WebDriver:DeleteSession")
            print("PASS", args.count)


if __name__ == "__main__":
    main()
