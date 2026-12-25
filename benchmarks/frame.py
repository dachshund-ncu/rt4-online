"""Measure standalone loopback startup or real file drop through a drawn map."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from time import perf_counter, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from browser_smoke import Browser, PLOTS_READY, free_port, process, wait_for
from ingest import Monitor


def connect(port):
    try:
        return socket.create_connection(("127.0.0.1", port), timeout=.5)
    except OSError:
        return None


def trial(folder, drop, root, spools):
    files = sorted(folder.glob("*.fits"))
    for path in files:
        path.read_bytes()
    port, driver = free_port(), free_port()
    profile = root / "profile"
    profile.mkdir()
    prefs = {"marionette.port": driver, "network.proxy.type": 1, "network.trr.mode": 5,
             "network.proxy.no_proxies_on": "127.0.0.1, localhost", "webgl.disabled": True}
    for protocol in ("http", "ssl"):
        prefs["network.proxy." + protocol] = "127.0.0.1"
        prefs["network.proxy." + protocol + "_port"] = 1
    (profile / "user.js").write_text("".join(
        f'user_pref("{k}", {json.dumps(v)});\n' for k, v in prefs.items()))
    args = ["firefox", "--headless", "--no-remote", "--profile", str(profile), "--marionette", "about:blank"]
    with process(args, root / "firefox.log", root), wait_for(lambda: connect(driver), "Firefox") as sock:
        sock.settimeout(120)
        browser = Browser(sock)
        browser.command("WebDriver:SetWindowRect", width=1366, height=820)
        command = [sys.executable, "-m", "rt4_online.cli", "--port", str(port), "--no-browser"]
        if not drop:
            command.append(str(folder / "*.fits"))
        scratch = root / "scratch"
        scratch.mkdir()
        start = perf_counter()
        server = subprocess.Popen(command, env=dict(os.environ, TMPDIR=str(scratch)), stdout=sys.stderr)
        try:
            with wait_for(lambda: connect(port), "Waitress"):
                listening = perf_counter() - start
            url = f"http://127.0.0.1:{port}/"
            if drop:
                browser.command("WebDriver:Navigate", url=url)
                browser.js("""
                    const picker = document.createElement('input');
                    picker.id = 'source'; picker.type = 'file'; picker.multiple = true;
                    document.body.append(picker);
                """)
                browser.command("WebDriver:ElementSendKeys", id=browser.element("#source"),
                                text="\n".join(map(str, files)))
            with Monitor(scratch, server.pid, include_spools=spools) as monitor:
                if drop:
                    start = perf_counter()
                    browser.js("""
                        const picker = document.querySelector('#source');
                        const dt = new DataTransfer();
                        for (const f of picker.files) dt.items.add(f);
                        picker.remove();
                        const target = document.querySelector('#drop-zone');
                        for (const type of ['dragover','drop'])
                            target.dispatchEvent(new DragEvent(type, {bubbles:true, cancelable:true, dataTransfer:dt}));
                        document.querySelector('#submit-files').click();
                    """)
                else:
                    browser.command("WebDriver:Navigate", url=url)
                while perf_counter() - start < 120:
                    ready = browser.js("""
                        const map = document.querySelector('#dynamic-spectrum-chart')?.scientificPlot;
                        if (!map?.image || !map.selection || map.rows.length !== arguments[0]) return false;
                        const pixels = map.bitmap.getImageData(0,0,map.image.width,map.image.height).data;
                        for (let i=3;i<pixels.length;i+=4*683) if (pixels[i]) return true;
                        return false;
                    """, len(files))
                    if ready:
                        break
                    sleep(.015)
                assert ready, browser.js("return document.body.innerText.slice(0,500)")
                frame = perf_counter() - start
                browser.until(PLOTS_READY, "linked previews")
                linked = perf_counter() - start
                timing = browser.js("""
                    const nav = performance.getEntriesByType('navigation')[0];
                    const map = performance.getEntriesByType('resource').find(e=>e.name.includes('transport=circular')
                        && e.name.includes('dynamic'));
                    return [nav.responseEnd, map?.duration, map?.transferSize, performance.now()-map?.responseEnd];
                """)
            print(json.dumps(dict(route="drop" if drop else "glob", n=len(files), frame=frame, linked=linked,
                                  listening=listening, navigation=timing, **monitor.peak)), flush=True)
            browser.command("WebDriver:DeleteSession")
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--spools", action="store_true", help="Sample deleted Linux upload spools too")
    args = parser.parse_args()
    for i in range(args.repeat):
        for drop in (False, True):
            with tempfile.TemporaryDirectory() as work:
                trial(args.folder.resolve(), drop, Path(work), args.spools)
