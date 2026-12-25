"""Loopback Firefox comparison. Select the implementation via PYTHONPATH."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import psutil

from browser_smoke import Browser, free_port, wait_for


def serve(directory, count, port):
    from copy import copy
    from dataclasses import replace
    from rt4_online import create_app
    from rt4_online.main import routes
    from waitress import serve as run

    files = sorted(directory.glob("*.fits"))
    if count == 65000:
        # Exercise the real transport and renderer without 65k FITS decodes.
        original = routes.load_dataset

        def synthetic(*args, **kwargs):
            ds = original(*args, **kwargs)
            rows = []
            for i in range(count):
                row = copy(ds._spectra[0])
                row.mjd += i
                for field in ("velocity_table", "i_tab", "v_tab", "lhc_tab", "rhc_tab"):
                    setattr(row, field, getattr(row, field)[960:1088])
                rows.append(row)
            return replace(ds, observation_ids=tuple(f"{i:032x}" for i in range(count)), _spectra=tuple(rows))

        routes.load_dataset = synthetic
        files = files[:1]
    run(create_app(files[:count]), listen=f"127.0.0.1:{port}")


def measure(directory, count, cycles):
    port, marionette = free_port(), free_port()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        (root / "user.js").write_text(f"""
user_pref("marionette.port", {marionette});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
""")
        server = subprocess.Popen([sys.executable, __file__, str(directory), str(count), "--port", str(port)])
        browser = subprocess.Popen(["firefox", "--headless", "--no-remote", "--profile", work, "--marionette",
                                    "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stop = threading.Event()
        peak = [0, 0]

        def sample():
            while not stop.wait(.025):
                for i, child in enumerate((server, browser)):
                    try:
                        proc = psutil.Process(child.pid)
                        rss = sum(p.memory_info().rss for p in [proc, *proc.children(recursive=True)])
                        peak[i] = max(peak[i], rss)
                    except psutil.NoSuchProcess:
                        pass

        monitor = threading.Thread(target=sample)
        monitor.start()
        try:
            def connect():
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.5):
                        return socket.create_connection(("127.0.0.1", marionette), timeout=.5)
                except OSError:
                    return None

            with wait_for(connect, "startup", 30) as channel:
                channel.settimeout(180)
                b = Browser(channel)
                b.command("WebDriver:SetTimeouts", script=180000, pageLoad=180000)
                b.command("WebDriver:SetWindowRect", width=1440, height=920)
                b.command("WebDriver:Navigate", url=f"http://127.0.0.1:{port}/")
                script = """
                const [cycles,done]=arguments, get=id=>document.getElementById(id);
                const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
                const plot=()=>get("dynamic-spectrum-chart")?.scientificPlot;
                const metrics=()=>{
                    const all=performance.getEntriesByType("resource").concat(performance.getEntriesByType("navigation"));
                    const science=all.filter(e=>e.initiatorType==="fetch" && !e.name.endsWith("/manifest"));
                    const maps=science.filter(e=>e.name.includes("dynamic-spectrum"));
                    const sum=(rows,key)=>rows.reduce((n,e)=>n+e[key],0);
                    return {maps:maps.length,mapBytes:sum(maps,"encodedBodySize"),fetches:science.length,
                        total:sum(all,"encodedBodySize"),wire:sum(all,"transferSize"),
                        derived:plot().data.samples?.derivedBytes ?? 0, canvases:document.querySelectorAll("canvas").length};
                };
                (async()=>{
                    while(!plot()?.frame.rect || get("dynamic-spectrum-chart").hidden) await frame();
                    await frame(); await frame();
                    const first=performance.now();
                    while(!get("light-curve-chart").scientificPlot?.frame.rect) await frame();
                    const result=[{first,...metrics()}];
                    for(let n=0;n<cycles;n++) {
                        const latencies=[];
                        for(const pol of ["V","LHC","RHC","I"]){
                            const start=performance.now(), select=get("polarization");
                            select.value=pol; select.dispatchEvent(new Event("change"));
                            while(plot()?.data?.polarization!==pol) await frame();
                            await frame(); await frame();
                            latencies.push(performance.now()-start);
                        }
                        result.push({latencies,...metrics()});
                    }
                    if (!cycles) return done(result);
                    const windows=[];
                    for (const [lo,hi] of [[-4.25,-3.9],[-2.7,-2.25]]){
                        get("open-velocity-integral").click();
                        const form=get("velocity-average-form");
                        form.elements.lower.value=lo; form.elements.upper.value=hi;
                        form.querySelectorAll("input[type=checkbox]").forEach(el=>el.checked=true);
                        const start=performance.now();
                        form.requestSubmit();
                        while(get("velocity-average-dialog").open) await frame();
                        get("tab-light").click(); await frame(); await frame();
                        windows.push(performance.now()-start);
                        get("tab-dynamic").click();
                    }
                    done([...result,{windows,...metrics()}]);
                })().catch(e=>done(String(e)));
                """
                for stage in (0, cycles):
                    # Separate the I-only high-water mark by sampling before switching.
                    result = b.command("WebDriver:ExecuteAsyncScript", script=script, args=[stage], sandbox=None)["value"]
                    assert isinstance(result, list), result
                    if result[0]["derived"]:
                        for state in result:
                            assert state["maps"] == 1 and state["derived"] == result[0]["derived"]
                            if "latencies" in state:
                                assert state["canvases"] == result[0]["canvases"]
                                assert state["fetches"] == result[0]["fetches"]
                    print(json.dumps(dict(count=count, cycles=stage, peak=peak.copy(), results=result)), flush=True)
                b.command("WebDriver:DeleteSession")
        finally:
            stop.set()
            monitor.join()
            for proc in (browser, server):
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("count", type=int)
    parser.add_argument("--port", type=int)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.port:
        serve(args.directory, args.count, args.port)
    else:
        for _ in range(args.runs):
            measure(args.directory, args.count, 3)
