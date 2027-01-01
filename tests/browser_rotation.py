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


def verify_plot_surface(browser):
    """RT4-058 union of visible canvas rectangles in CSS pixels."""
    area = browser.js("""
        const w = innerWidth, h = innerHeight, pixels = new Uint8Array(w*h);
        for (const canvas of document.querySelectorAll('canvas')) {
            if (getComputedStyle(canvas).visibility !== 'visible') continue;
            const r = canvas.getBoundingClientRect();
            const left = Math.max(0, Math.round(r.left)), right = Math.min(w, Math.round(r.right));
            if (left >= right) continue;
            for (let y=Math.max(0, Math.round(r.top)); y<Math.min(h, Math.round(r.bottom)); ++y)
                pixels.fill(1, y*w+left, y*w+right);
        }
        const panel = document.getElementById('rotation');
        return {width:w, height:h, fraction:pixels.reduce((a,b) => a+b, 0)/(w*h),
            fits:panel.scrollHeight <= panel.clientHeight+1 && ['save','export'].every(id => {
                const r = document.getElementById('rotate-'+id).getBoundingClientRect();
                return r.width > 0 && r.height > 0 && r.right <= w && r.bottom <= h;
            })};
    """)
    assert area["fits"] and area["fraction"] >= .53, area
    print("Rotation surface", area)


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
    summary = js("return button('summary').textContent")
    browser.click("#rotate-toggle")
    browser.click("#tab-light")
    browser.click("#tab-spectrum")
    browser.click("#tab-dynamic")
    assert js("return document.getElementById('rotation-count').textContent") == "1 unsaved"
    browser.click("#rotate-toggle")
    assert js("return button('summary').textContent") == summary
    assert js("return samples('LHC')") == original[1:] + original[:1]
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
    assert js("return question.startsWith('Undo all unsaved rotations in the entire loaded dataset?')")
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


SCOPE_SERVER = """
from pathlib import Path
import sys
from waitress import serve
from rt4_online import create_app
app = create_app(config=dict(ARCHIVE_ROOT=Path.cwd()/"input",
    ARCHIVE_INDEX=Path.cwd()/"index.zip", ARCHIVE_ENABLE_ALL=True))
serve(app, host="127.0.0.1", port=int(sys.argv[1]))
"""


def scope_inputs(root, fixtures):
    from rt4_online.archive_live import refresh
    from test_archive_collections import variant

    band = root / "input/109.871+2.114/m_band"
    variant(band / "first.fits", "cepa", 0)
    variant(band / "second.fits", "CepA", 1)
    refresh(root / "input", root / "index.zip")
    names = ("g30p398_57525988.fits", "g24p148_57755369.fits")
    if fixtures:
        return [fixtures.resolve() / name for name in names]
    return [variant(root / name, name.split("_")[0], i) for i, name in enumerate(names)]


def verify_scope(browser, url, paths):
    js = browser.js
    # Mixed OBJECT uploads with both baselines, identical labels, then archive aliases.
    for files, save_first in ((paths, False), (paths, True), (SAMPLES[:2], False), (None, False)):
        archive = files is None
        browser.command("WebDriver:DeleteAllCookies")
        browser.command("WebDriver:Navigate", url=url + ("archive" if archive else ""))
        if archive:
            assert js("return document.querySelectorAll('#archive-aliases :checked').length") == 2
            browser.click("#archive-form button")
        else:
            browser.files(*files)
            browser.click("#submit-files")
        browser.until(PLOTS_READY, "Load pair")
        browser.click("#rotate-toggle")
        js("""
            window.plot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
            window.button = key => document.getElementById('rotate-' + key);
            window.finished = () => !button('summary').textContent.includes('Pending');
            window.rows = () => [0,1].map(i => Array.from(plot.data.samples.row('LHC',i)));
            window.camera = () => [plot.selection, plot.frame.range];
            window.rotate = step => {button('step').value = step; button('plus').click();};
        """)
        browser.choose_observation(1)
        if save_first:
            original = js("return rows()[0]")
            js("rotate(1)")
            browser.until("return finished()", "Initial edit")
            browser.click("#rotate-save")
            browser.command("WebDriver:AcceptAlert")
            browser.until("return finished() && button('summary').textContent.includes('Session save')", "Save")
            assert js("return rows()[0]") != original
        baseline = js("return rows()")
        js("rotate(5)")
        browser.until("return finished()", "First edit")
        browser.choose_observation(2)
        js("rotate(3)")
        browser.until("return finished()", "Second edit")
        shifted = [row[n:] + row[:n] for row, n in zip(baseline, (5, 3))]
        assert js("return rows()") == shifted
        full = js("return camera()[1].x")
        browser.click("#range-menu summary")
        browser.click('[data-bound="first-epoch"]')
        camera = js("return camera()")
        assert camera[1]["x"] != full
        scope = "for archive source 109.871+2.114" if archive else "in the entire loaded dataset"
        collection = " in the loaded collection" if archive else ""
        prompt = (f"Undo all unsaved rotations {scope}?\n\nThis will affect 2 observations{collection}, "
                  "including any outside the current view.\n\nSession saves will be preserved.")
        assert js("return button('undo_all').title") == prompt
        revision = js("return document.querySelector('#viewer').dataset.datasetUrl")
        for answer in ("Dismiss", "Accept"):
            browser.click("#rotate-undo_all")
            assert browser.command("WebDriver:GetAlertText")["value"] == prompt
            browser.command("WebDriver:" + answer + "Alert")
            browser.until("return finished()", "Undo confirmation")
            assert js("return camera()") == camera
            if answer == "Dismiss":
                assert js("return rows()") == shifted
                assert js("return document.querySelector('#viewer').dataset.datasetUrl") == revision
                assert js("return button('undo').title.includes('Last +3 ch') && button('undo_all').title") == prompt
        assert js("return rows()") == baseline
        assert js("return button('undo_all').disabled && button('undo').disabled")
        assert scope in js("return button('result').textContent")
        print("PASS", scope, [p.name for p in files] if files else "aliases", "saved", save_first)

    # Limit the same archive source to one OBJECT before opening it.
    browser.command("WebDriver:DeleteAllCookies")
    browser.command("WebDriver:Navigate", url=url + "archive")
    browser.click("#object-filter summary")
    browser.click("#archive-aliases input:checked")
    browser.click("#object-filter summary")
    browser.click("#archive-form button")
    browser.until(PLOTS_READY, "One archive alias")
    browser.click("#rotate-toggle")
    browser.click("#rotate-plus")
    browser.until("return !document.querySelector('#rotate-undo_all').disabled", "One affected observation")
    browser.click("#rotate-undo_all")
    question = browser.command("WebDriver:GetAlertText")["value"]
    assert question.startswith("Undo all unsaved rotations for archive source 109.871+2.114?")
    assert "1 observation in the loaded collection" in question
    browser.command("WebDriver:AcceptAlert")
    browser.until("return document.querySelector('#rotate-result').textContent.includes('Rotations undone')",
                  "Undo single alias")
    print("PASS single archive alias")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dpr", type=float, default=1)
    parser.add_argument("--scope", action="store_true", help="Exercise mixed uploads and archive aliases")
    parser.add_argument("--fixtures", type=Path, help="Directory with the G30.398 and G24.148 FITS pair")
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
        if args.scope:
            paths = scope_inputs(root, args.fixtures)
            server = [sys.executable, "-c", SCOPE_SERVER, str(port)]
        else:
            paths = [str(copyfile(SAMPLES[i % len(SAMPLES)], root / f"epoch-{i:04d}.fits"))
                     for i in range(args.count)]
            server = [str(args.launcher.absolute()), "--no-browser", "--port", str(port), *paths]

        def connect():
            try:
                with urlopen(url + "static/scripts/viewer.js", timeout=0.5):
                    return socket.create_connection(("127.0.0.1", remote), timeout=0.5)
            except OSError:
                return None

        with process(server, root / "server", root), \
                process(["firefox", "--headless", "--no-remote", "--profile", str(profile), "--marionette", "about:blank"],
                     root / "firefox", root), wait_for(connect, "Firefox startup") as channel:
            channel.settimeout(120)
            browser = Browser(channel)
            browser.command("WebDriver:SetWindowRect", width=1600, height=1050)
            browser.command("WebDriver:Navigate", url=url)
            if args.scope:
                verify_scope(browser, url, paths)
                browser.command("WebDriver:DeleteSession")
                return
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
                if args.dpr == 1 and width in (1366, 2560):
                    assert geometry[:2] == [width, height]
                    verify_plot_surface(browser)
            browser.command("WebDriver:DeleteSession")
            print("PASS", args.count)


if __name__ == "__main__":
    main()
