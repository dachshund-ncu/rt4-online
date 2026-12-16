"""Verify SSDDR workspace capacity and simultaneous queued starts using Chrome and systemd user services."""

import argparse
import asyncio
from base64 import b64decode, b64encode
from collections import Counter
from contextlib import suppress
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
import socket
from statistics import median
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
from uuid import uuid4

from websockets.asyncio.client import connect


INSTRUMENT = r"""
(async () => {
    const epoch = () => performance.timeOrigin + performance.now();
    const byId = id => document.getElementById(id);
    const button = byId('open-archive');
    const file = document.createElement('input');
    file.type = 'file';
    file.id = 'benchmark-fixture';
    file.hidden = true;
    document.body.append(file);
    const record = window.benchmark = {};
    window.benchmarkSchedule = (kind, at) => setTimeout(() => {
        if (kind === 'upload') {
            const transfer = new DataTransfer();
            transfer.items.add(file.files[0]);
            record.upload = epoch();
            byId('welcome').dispatchEvent(new DragEvent('drop', {
                bubbles: true, cancelable: true, dataTransfer: transfer
            }));
        } else if (!button.disabled && button.textContent.trim() === 'Start reduction') {
            button.click();
        }
    }, Math.max(0, at - epoch()));
    button.addEventListener('click', () => {
        record.click = epoch();
        delete record.drawn;
        delete record.paint;
    }, {capture: true});
    byId('archive').addEventListener('change', () => {
        record.upload = epoch();
        record.pickerSelections = (record.pickerSelections || 0) + 1;
    }, {capture: true});
    const send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (...args) {
        this.addEventListener('loadend', () => {
            if (this.status === 200) record.uploadFinished = epoch();
        }, {once: true});
        return send.apply(this, args);
    };
    const fetchReview = window.fetch;
    window.fetch = async (...args) => {
        const response = await fetchReview(...args);
        if (String(args[0]).endsWith('/open')) {
            const {entry, state} = await response.clone().json();
            const job = (state || entry)?.job;
            if (job?.queue_wait_ms != null) record.queueWait = job.queue_wait_ms;
            if (job?.status === 'queued') record.queued = true;
            if (job?.status === 'preparing') record.preparing = true;
        }
        return response;
    };
    const moduleUrl = new URL('./static/review_plot.js', location.href);
    const {SpectrumPlot} = await import(moduleUrl);
    const draw = SpectrumPlot.prototype.draw;
    SpectrumPlot.prototype.draw = function (...args) {
        const result = draw.apply(this, args);
        const canvas = this.canvas;
        if (record.click && record.drawn === undefined && canvas.id === 'overview'
            && canvas.clientWidth > 0 && canvas.clientHeight > 0
            && this.right > this.left && this.bottom > this.top
            && this.data?.traces.some(trace => !this.isHidden(trace) && !trace.points
                && trace.samples.filter(Number.isFinite).length > 1)) {
            record.drawn = epoch();
            const rect = canvas.getBoundingClientRect();
            record.canvasInViewport = rect.top >= 0 && rect.left >= 0
                && rect.bottom <= innerHeight && rect.right <= innerWidth;
            // A callback in the following rendering cycle follows the canvas draw.
            requestAnimationFrame(() => { record.paint = epoch(); });
        }
        return result;
    };
    return true;
})()
"""

STATE = r"""
(() => {
    const $ = id => document.getElementById(id);
    return {
        ...window.benchmark,
        uploadDone: $('archive-transfer').hidden && Boolean($('status').textContent),
        uploaded: $('archive-rows').rows.length,
        uploadError: $('archive-errors').textContent,
        status: $('status').textContent,
        statusKind: $('status').dataset.kind,
        ready: !$('open-archive').disabled && $('open-archive').textContent.trim() === 'Start reduction',
        jobVisible: !$('observation-preparation').hidden,
        workspace: !$('workspace').hidden,
        previewError: !$('retry-scan-preview').hidden ? $('scan-preview-note').textContent : '',
        bbc: [$('bbc-lhc').value, $('bbc-rhc').value],
        mode: $('observing-mode').value,
        title: $('work-title').textContent,
        browserVisibility: document.visibilityState,
    };
})()
"""


class DevTools:
    def __init__(self, socket):
        self.socket = socket
        self.sequence = 0
        self.pending = {}
        self.events = {}
        self.reader = asyncio.create_task(self.read())

    async def read(self):
        try:
            async for message in self.socket:
                message = json.loads(message)
                if "id" in message:
                    self.pending[message["id"]].set_result(message)
                    continue
                method = message["method"]
                if method.startswith("Network.") or method == "Runtime.exceptionThrown":
                    self.events.setdefault(message.get("sessionId"), []).append(message)
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(ConnectionError("Chrome DevTools disconnected"))

    async def call(self, method, params=None, session=None):
        self.sequence += 1
        identifier = self.sequence
        future = self.pending[identifier] = asyncio.get_running_loop().create_future()
        message = {"id": identifier, "method": method, "params": params or {}}
        if session is not None:
            message["sessionId"] = session
        await self.socket.send(json.dumps(message))
        try:
            reply = await asyncio.wait_for(asyncio.shield(future), 20)
        finally:
            self.pending.pop(identifier)
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']}")
        return reply["result"]

    async def evaluate(self, session, expression, *, promise=False):
        result = await self.call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": promise,
        }, session)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result["result"].get("value")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def wait(predicate, seconds, description):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if result := await predicate():
            return result
        await asyncio.sleep(.075)
    raise RuntimeError(description)


def setup(args):
    manifest = json.loads((args.salsa / "tests/reference/ssddr/manifest.json").read_bytes())
    astronomy = args.output / "astronomy"
    astronomy.mkdir()
    resources = manifest["astronomy"]
    assert sha256(args.de430.read_bytes()).hexdigest() == resources["DE430"]["sha256"]
    (astronomy / "de430.bsp").symlink_to(args.de430)
    for name in ("IERS_A", "IERS_B", "IERS_B_bundled", "leap_seconds"):
        resource = resources[name]
        snapshot = args.salsa / "tests/data/regression/astronomy" / resource["snapshot"]
        content = gzip.decompress(snapshot.read_bytes())
        assert sha256(content).hexdigest() == resource["sha256"]
        (astronomy / snapshot.stem).write_bytes(content)
    cache_records = {}
    downloaded_at = time.time()
    for band in ("CALTAB_M", "CALTAB_X"):
        cache_records[band] = {"version": 1, "band": band, "downloaded_at": downloaded_at}
        for side, file_side in (("lhc", "L1"), ("rhc", "R1")):
            name = f"calibration/{band}-CALTAB_{file_side}.txt.gz"
            snapshot = args.salsa / "tests/reference/ssddr" / name
            assert sha256(snapshot.read_bytes()).hexdigest() == manifest["artifacts"][name]["sha256"]
            cache_records[band][side] = b64encode(gzip.decompress(snapshot.read_bytes())).decode()
    return astronomy, cache_records


def connections(port):
    tag = f"0100007F:{port:04X}"
    return sum(row.split()[1] == tag and row.split()[3] == "01"
               for row in Path("/proc/net/tcp").read_text().splitlines()[1:])


async def install_probe(cdp, session):
    async def loaded():
        return await cdp.evaluate(session, "document.readyState === 'complete' && Boolean(document.getElementById('archive-rows'))")

    await wait(loaded, 60, "Workspace page did not load")
    assert await cdp.evaluate(session, INSTRUMENT, promise=True)


async def select_files(cdp, session, selector, files):
    document = await cdp.call("DOM.getDocument", session=session)
    node = await cdp.call("DOM.querySelector", {"nodeId": document["root"]["nodeId"], "selector": selector}, session)
    await cdp.call("DOM.setFileInputFiles", {"files": [str(path) for path in files], "nodeId": node["nodeId"]}, session)


async def prepare_page(cdp, base, fixture):
    context = (await cdp.call("Target.createBrowserContext", {"disposeOnDetach": True}))["browserContextId"]
    target = (await cdp.call("Target.createTarget", {"url": "about:blank", "browserContextId": context}))["targetId"]
    session = (await cdp.call("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"]
    await cdp.call("Page.enable", session=session)
    await cdp.call("Runtime.enable", session=session)
    await cdp.call("Network.enable", session=session)
    # Release page-load sockets before the workload. Uploads and reduction requests use normal headers.
    await cdp.call("Network.setExtraHTTPHeaders", {"headers": {"Connection": "close"}}, session)
    await cdp.call("Emulation.setDeviceMetricsOverride", {
        "width": 1366, "height": 900, "deviceScaleFactor": 1, "mobile": False,
    }, session)
    await cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, session)
    await cdp.call("Page.navigate", {"url": base}, session)

    await install_probe(cdp, session)
    cookies = (await cdp.call("Network.getCookies", {"urls": [base]}, session))["cookies"]
    owner = next(cookie["value"] for cookie in cookies if cookie["name"] == "ssddr_online_session")
    if fixture is not None:
        await select_files(cdp, session, "#benchmark-fixture", [fixture])
        assert await cdp.evaluate(session, "document.getElementById('benchmark-fixture').files[0].size") == fixture.stat().st_size
    await cdp.call("Network.setExtraHTTPHeaders", {"headers": {}}, session)
    return session, owner


def network(events):
    requests, responses, failed = [], [], []
    outstanding = {}
    for entry in events:
        params = entry["params"]
        method = entry["method"]
        identifier = params.get("requestId")
        if method == "Network.requestWillBeSent":
            request = params["request"]
            path = urlsplit(request["url"]).path
            if path == "/review" or path.startswith("/review/"):
                item = {"id": identifier, "method": request["method"], "path": path,
                        "time": params["wallTime"], "headers": {
                            key: value for key, value in request["headers"].items()
                            if key.lower() == "connection"}}
                outstanding[identifier] = item
                requests.append(item)
        elif identifier in outstanding and method == "Network.responseReceived":
            item = outstanding[identifier]
            responses.append({**item, "status": params["response"]["status"],
                              "response_time": params["timestamp"], "connection": params["response"]["connectionId"]})
        elif identifier in outstanding and method == "Network.loadingFailed":
            failed.append({**outstanding.pop(identifier), "error": params["errorText"]})
        elif identifier in outstanding and method == "Network.loadingFinished":
            outstanding.pop(identifier)
    return {"requests": requests, "responses": responses, "failed": failed, "pending": list(outstanding.values())}


def disk_usage(root, pids=()):
    """Allocated filesystem blocks, including open unlinked server files."""
    counted = set()
    blocks = 0

    def add(path):
        nonlocal blocks
        with suppress(FileNotFoundError, ProcessLookupError, PermissionError):
            info = path.stat()
            key = info.st_dev, info.st_ino
            if key not in counted:
                counted.add(key)
                blocks += info.st_blocks

    add(root)
    for folder, directories, files in os.walk(root):
        for name in (*directories, *files):
            add(Path(folder) / name)
    for pid in pids:
        with suppress(FileNotFoundError, ProcessLookupError, PermissionError):
            for fd in Path(f"/proc/{pid}/fd").iterdir():
                with suppress(FileNotFoundError, ProcessLookupError, PermissionError):
                    if os.readlink(fd).startswith(str(root) + "/"):
                        add(fd)
    return blocks * 512


def snapshots(storage):
    return {path.parent.parent.name for path in storage.glob("ssddr-online-*/review-*/data/prepared.pickle")}


async def workspace_case(cdp, session, base, raw, storage, root):
    files = root / "picker"
    files.mkdir()
    archives = []
    for index in range(1, 201):
        path = files / f"{index:03d}-{raw.name}"
        copyfile(raw, path)
        archives.append(path)
    await select_files(cdp, session, "#archive", archives)

    async def uploads_done():
        state = await cdp.evaluate(session, STATE)
        return state if state.get("upload") and state["uploadDone"] else None

    uploaded = await wait(uploads_done, 360, "200-archive picker did not finish")
    assert uploaded["pickerSelections"] == 1 and uploaded["uploaded"] == 200 and not uploaded["uploadError"], uploaded
    rows = await cdp.evaluate(session, """[...document.querySelector('#archive-rows').rows]
        .map(row => [row.dataset.observation, row.cells[0].textContent, row.cells[1].textContent])""")
    assert len({row[0] for row in rows}) == 200
    assert {row[1] for row in rows} == {path.name for path in archives}
    assert {row[2] for row in rows} == {"Not started"}
    assert not snapshots(storage)
    raw_paths = list(storage.glob("ssddr-online-*/review-*/observation.tar.bz2"))
    assert len(raw_paths) == 200 and all(path.stat().st_size == raw.stat().st_size for path in raw_paths)
    last_id, last_name, _ = rows[-1]
    print("A: 200 unique RAW entries admitted; zero snapshots before Start", flush=True)

    async def select_and_click(identifier):
        return await cdp.evaluate(session, f"""(() => {{
            const row = document.querySelector('[data-observation="{identifier}"]');
            row.scrollIntoView({{block: 'nearest'}});
            row.click();
            document.querySelector('#open-archive').click();
            return row.getAttribute('aria-selected') === 'true';
        }})()""")

    async def painted():
        state = await cdp.evaluate(session, STATE)
        return state if state.get("paint") else None

    assert await select_and_click(last_id)
    initial = await wait(painted, 30, "The last observation did not paint")
    assert initial["bbc"] == ["3", "4"] and initial["canvasInViewport"]
    assert last_name in await cdp.evaluate(session, "document.querySelector('#observation').textContent")
    assert snapshots(storage) == {f"review-{last_id}"}
    await cdp.evaluate(session, "document.querySelector('#accept').click(); void 0")

    async def accepted():
        return await cdp.evaluate(session, """document.querySelector('#pair-list').textContent.includes('accepted')
            && !document.querySelector('#back-workspace').disabled""")

    await wait(accepted, 15, "Accepting the first scan did not persist its decision")
    await cdp.evaluate(session, """document.querySelector('#back-workspace').click();
        document.querySelector('#archive-rows tr').click(); void 0""")
    assert await cdp.evaluate(session, """!document.querySelector('#welcome').hidden
        && document.querySelector('#archive-rows tr').getAttribute('aria-selected') === 'true'
        && document.querySelector('#open-archive').textContent.includes('Start reduction')""")
    [cache] = storage.glob(f"ssddr-online-*/review-{last_id}/data/cache.pickle")
    cache.unlink()
    await cdp.call("Page.navigate", {"url": base}, session)
    await install_probe(cdp, session)
    assert await cdp.evaluate(session, "document.querySelector('#archive-rows').rows.length") == 200
    assert await select_and_click(last_id)
    resumed = await wait(painted, 30, "The reduction did not resume after cache eviction and reload")
    assert await accepted()
    assert snapshots(storage) == {f"review-{last_id}"}
    assert len(list(storage.glob("ssddr-online-*/review-*/observation.tar.bz2"))) == 200
    return {"uploads": 200, "picker_selections": 1, "prepared": 1, "last_entry": last_name, "resumed_existing_decision": True,
            "first_start_to_paint_ms": initial["paint"] - initial["click"],
            "resume_to_paint_ms": resumed["paint"] - resumed["click"]}


async def run(args, scenario, astronomy, cache_records):
    count = 1 if scenario == "A" else 15
    picker_case = scenario == "A" and not args.legacy_baseline
    root = args.output / scenario
    root.mkdir()
    scratch = root / "temp"
    scratch.mkdir()
    calibration = root / "cache/ssddr-online/calibration"
    calibration.mkdir(parents=True)
    for band, record in cache_records.items():
        (calibration / f"{band}.json").write_text(json.dumps(record))
    state_home = root / "state"
    storage = scratch if args.legacy_baseline else state_home / "ssddr-online/workspaces"
    for path in [args.archive, *astronomy.iterdir()]:
        with path.open("rb") as stream:
            while stream.read(1024 * 1024):
                pass

    port = free_port()
    base = f"http://127.0.0.1:{port}/"
    unit = f"ssddr-local-bench-{count}-{uuid4().hex[:8]}.service"
    launcher = [str(args.launcher), "--port", str(port), "--astronomy-dir", str(astronomy)]
    if args.workers is not None:
        launcher.extend(("--workers", str(args.workers)))
    server = [
        "systemd-run", "--user", "--quiet", "--collect", f"--unit={unit}",
        f"--property=WorkingDirectory={Path.cwd()}", "--property=MemoryAccounting=yes",
        f"--property=StandardOutput=file:{root / 'server.log'}", "--property=StandardError=inherit",
        f"--setenv=TMPDIR={scratch}", f"--setenv=XDG_CACHE_HOME={root / 'cache'}",
        f"--setenv=XDG_STATE_HOME={state_home}",
        *launcher,
    ]
    metadata = {"scenario": scenario, "sessions": count, "launcher": launcher, "astronomy_resources": str(astronomy),
                "workers": None if args.legacy_baseline else args.workers or 1,
                "legacy_baseline": args.legacy_baseline,
                "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                "working_tree": subprocess.check_output(["git", "status", "--short"], text=True).splitlines(),
                "raw_sha256": sha256(args.archive.read_bytes()).hexdigest()}
    subprocess.run(server, check=True)
    try:
        group = subprocess.check_output(["systemctl", "--user", "show", unit, "-p", "ControlGroup", "--value"],
                                        text=True).strip()
        cgroup = Path("/sys/fs/cgroup" + group)
        async def server_ready():
            try:
                with urlopen(base, timeout=1) as response:
                    return response.status == 200
            except OSError:
                return False
        await wait(server_ready, 30, "SSDDR Online did not start")
        assert "Could not load SSDDR calibration cache" not in (root / "server.log").read_text()

        profile = root / "chrome"
        browser_log = (root / "chrome.log").open("wb")
        browser = subprocess.Popen([
            str(args.chrome), "--headless", "--no-sandbox", "--disable-background-networking", "--no-first-run",
            "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows", "--remote-debugging-port=0",
            f"--user-data-dir={profile}", "about:blank",
        ], stdout=browser_log, stderr=subprocess.STDOUT)
        try:
            async def devtools_address():
                try:
                    port, path = (profile / "DevToolsActivePort").read_text().splitlines()
                    return f"ws://127.0.0.1:{port}{path}"
                except (FileNotFoundError, ValueError):
                    return None

            address = await wait(devtools_address, 30, "Chrome DevTools did not start")
            async with connect(address, max_size=32 * 1024 * 1024) as ws:
                cdp = DevTools(ws)
                try:
                    pages = []
                    for first in range(0, count, 3):
                        pages.extend(await asyncio.gather(*[
                            prepare_page(cdp, base, None if picker_case else args.archive)
                            for _ in range(first, min(first + 3, count))
                        ]))
                    sessions, cookies = zip(*pages)
                    assert len(set(sessions)) == len(set(cookies)) == count

                    async def no_connections():
                        return connections(port) == 0

                    await wait(no_connections, 145, "Setup sockets did not drain before uploads")
                    print(f"{scenario}: {count} isolated browser contexts ready", flush=True)
                    phase_processes = {}
                    disk_peak = 0
                    preparation_peak = 0

                    async def sample_processes():
                        nonlocal disk_peak, preparation_peak
                        while True:
                            pids = (cgroup / "cgroup.procs").read_text().split()
                            preparations = 0
                            for pid in pids:
                                with suppress(FileNotFoundError, ProcessLookupError):
                                    command = Path(f"/proc/{pid}/cmdline").read_bytes().decode().rstrip("\0").replace("\0", " ")
                                    if command:
                                        phase_processes[pid] = command
                                    preparations += "rt4_simple_fits_viewer.ssddr.worker prepare " in command
                            preparation_peak = max(preparation_peak, preparations)
                            disk_peak = max(disk_peak, disk_usage(storage, pids))
                            await asyncio.sleep(.1)

                    async def barrier(kind, members, target):
                        await asyncio.gather(*[
                            cdp.evaluate(session, f"window.benchmarkSchedule({json.dumps(kind)}, {target}); void 0")
                            for session in members
                        ])
                        assert time.time() * 1000 < target, f"Missed scheduling barrier for {kind}"

                    async def states():
                        return await asyncio.gather(*[cdp.evaluate(session, STATE) for session in sessions])

                    async def wait_phase(current, terminal, seconds):
                        deadline = time.monotonic() + seconds
                        next_status = time.monotonic() + 10
                        while True:
                            statuses = await states()
                            finished = sum(terminal(state, index) for index, state in enumerate(statuses))
                            if finished == len(statuses) or time.monotonic() >= deadline:
                                return statuses, [i for i, state in enumerate(statuses) if not terminal(state, i)]
                            if time.monotonic() >= next_status:
                                print(f"{count}: {current}: {finished}/{count} terminal", flush=True)
                                next_status += 10
                            await asyncio.sleep(.125)

                    fd = os.open(cgroup / "memory.peak", os.O_RDWR)
                    sampler = asyncio.create_task(sample_processes())
                    try:
                        os.write(fd, b"0")
                        baseline = int((cgroup / "memory.current").read_text())
                        if picker_case:
                            metadata.update(await workspace_case(cdp, sessions[0], base, args.archive, storage, root))
                            upload_state, final = await states(), await states()
                            upload_timeouts, start_timeouts, admitted = [], [], [0]
                        else:
                            await barrier("upload", sessions, time.time() * 1000 + 500)
                            upload_state, upload_timeouts = await wait_phase(
                                "upload", lambda state, _: bool(state.get("upload") and state["uploadDone"]), 180)
                            admitted = [i for i, state in enumerate(upload_state) if state["ready"] and i not in upload_timeouts]
                            assert all(upload_state[i]["mode"] == "frequency-switch" for i in admitted)
                            print(f"{scenario}: {len(admitted)}/{count} uploads admitted, {len(upload_timeouts)} timed out; "
                                  f"starting reduction in all admitted contexts together", flush=True)
                            if admitted:
                                await barrier("click", [sessions[i] for i in admitted], time.time() * 1000 + 300)
                            final, start_timeouts = await wait_phase(
                                "reduction", lambda state, i: i not in admitted or
                                bool(state.get("click") and (state.get("paint") or
                                     (not state["jobVisible"] and state["statusKind"] == "error") or state["previewError"])), 210)
                        peak = int(os.pread(fd, 100, 0).strip())
                        memory_stat_end = (cgroup / "memory.stat").read_text()
                        swap_end = int((cgroup / "memory.swap.current").read_text())
                        disk_end = disk_usage(storage, (cgroup / "cgroup.procs").read_text().split())
                        disk_peak = max(disk_peak, disk_end)
                    finally:
                        os.close(fd)
                        sampler.cancel()
                        with suppress(asyncio.CancelledError):
                            await sampler

                    exchanges = [network(cdp.events.get(session, [])) for session in sessions]
                    participants = []
                    for i, (state, uploads, exchange) in enumerate(zip(final, upload_state, exchanges)):
                        outcome = ("upload timeout" if i in upload_timeouts else "upload rejected" if i not in admitted
                                   else "start/paint timeout" if i in start_timeouts else
                                   "spectrum" if state.get("paint") else "reduction rejected")
                        row = {"session": i + 1, "outcome": outcome, "upload_state": uploads, "state": state,
                               **exchange}
                        if outcome == "spectrum":
                            assert state["canvasInViewport"] and state["bbc"] == ["3", "4"], state
                            row["start_to_canvas_draw_ms"] = state["drawn"] - state["click"]
                            row["start_to_paint_ms"] = state["paint"] - state["click"]
                            if not picker_case:
                                row["upload_to_paint_ms"] = state["paint"] - uploads["upload"]
                                row["upload_complete_to_paint_ms"] = state["paint"] - uploads["uploadFinished"]
                                if not args.legacy_baseline:
                                    row["queue_wait_ms"] = state["queueWait"]
                                    assert state["queued"], state
                        participants.append(row)

                    for event in (entry for exchange in exchanges for entry in exchange["responses"]):
                        assert not event["headers"], "Setup Connection header leaked to benchmark requests"
                    conflicts = Counter(
                        f"{response['method']} " + ("/review/<id>/" + response["path"].split("/")[-1]
                                                    if response["path"].count("/") == 3 else response["path"])
                        for item in participants for response in item["responses"] if response["status"] == 409
                    )
                    starts = [state["click"] for state in final if state.get("click")]
                    uploads = [state["upload"] for state in upload_state if state.get("upload")]
                    timings = ([metadata["first_start_to_paint_ms"]] if picker_case else
                               [p["start_to_paint_ms"] for p in participants if "start_to_paint_ms" in p])
                    status_counts = Counter(response["status"] for item in participants for response in item["responses"])
                    if scenario == "B" and len(starts) == count:
                        assert max(starts) - min(starts) < 100, "Start clicks missed the synchronized burst"
                    assert preparation_peak <= (args.workers or 1), "Too many concurrent preparations"
                    if count == 15 and not args.legacy_baseline and len(timings) == count:
                        assert preparation_peak == (args.workers or 1), "Did not observe all configured workers preparing"
                    metadata.update(
                        outcome="PASS" if (all(p["outcome"] == "spectrum" for p in participants)
                                           and not any(status_counts[code] for code in (409, 429, 503, 504))
                                           and not any(p["failed"] or p["pending"] for p in participants)) else "FAIL",
                        peak_server_bytes=peak, peak_disk_bytes=disk_peak, disk_bytes_at_finish=disk_end,
                        http_status_counts=dict(status_counts),
                        longest_upload_to_paint_ms=max((p.get("upload_to_paint_ms", 0) for p in participants), default=0),
                        longest_upload_complete_to_paint_ms=max((p.get("upload_complete_to_paint_ms", 0) for p in participants), default=0),
                        maximum_queue_wait_ms=max((p["queue_wait_ms"] for p in participants if "queue_wait_ms" in p), default=None),
                        peak_concurrent_preparations=preparation_peak, baseline_server_bytes=baseline, server_cgroup=group,
                        processes=phase_processes, memory_stat_end=memory_stat_end, swap_end_bytes=swap_end,
                        upload_skew_ms=max(uploads) - min(uploads) if uploads else None,
                        start_skew_ms=max(starts) - min(starts) if starts else None,
                        start_clicks=len(starts), http_409=dict(conflicts), median_painted_ms=median(timings) if timings else None,
                        longest_painted_ms=max(timings, default=None),
                        outcomes=dict(Counter(p["outcome"] for p in participants)), participants=participants)
                    (root / "results.json").write_text(json.dumps(metadata, indent=2) + "\n")
                    print(json.dumps({key: value for key, value in metadata.items()
                                      if key not in {"participants", "memory_stat_end"}}, indent=2), flush=True)
                    for i, outcome in enumerate(participants):
                        if outcome["outcome"] == "spectrum":
                            shot = await cdp.call("Page.captureScreenshot", {"format": "png"}, sessions[i])
                            (root / f"spectrum-{i + 1:02}.png").write_bytes(b64decode(shot["data"]))
                            break
                finally:
                    cdp.reader.cancel()
                    with suppress(asyncio.CancelledError):
                        await cdp.reader
        finally:
            browser.terminate()
            try:
                browser.wait(timeout=10)
            except subprocess.TimeoutExpired:
                browser.kill()
                browser.wait()
            browser_log.close()
    finally:
        subprocess.run(["systemctl", "--user", "stop", unit], check=False)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "de430", "chrome", "launcher", "salsa", "output"):
        parser.add_argument(f"--{name}", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--scenario", choices=("A", "B", "both"), default="both")
    parser.add_argument("--workers", type=int, choices=range(1, 5), help="opt in to this many launcher worker slots")
    parser.add_argument("--legacy-baseline", action="store_true", help="upload one archive per session against the original launcher")
    args = parser.parse_args()
    if args.legacy_baseline and args.workers is not None:
        parser.error("The original launcher has no worker-count option.")
    args.output.mkdir(parents=True)
    astronomy, cache_records = setup(args)
    scenarios = ("A", "B") if args.scenario == "both" else (args.scenario,)
    failed = False
    for scenario in scenarios:
        try:
            await run(args, scenario, astronomy, cache_records)
            failed |= json.loads((args.output / scenario / "results.json").read_bytes())["outcome"] != "PASS"
        except Exception as exc:
            failed = True
            path = args.output / scenario / "results.json"
            if not path.exists():
                path.write_text(json.dumps({"scenario": scenario, "outcome": "FAIL", "error": str(exc)}, indent=2))
            import traceback
            traceback.print_exc()
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
