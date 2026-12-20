"""Loopback CPU benchmark using genuine RAW, private Waitress and signed sessions."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import re
import resource
import signal
import subprocess
import sys
import tempfile
from threading import Barrier, Event, Thread
from time import monotonic, sleep
from zipfile import ZipFile

import psutil
import requests


def serve(args):
    from waitress import create_server
    from rt4_simple_fits_viewer.ssddr import create_app

    app = create_app(astronomy_dir=args.astronomy, config={
        "SSDDR_CALIBRATION_REFRESH": False, "SSDDR_WORKSPACE_DIR": args.root,
        "SSDDR_CALIBRATION_CACHE_DIR": args.root / "tables",
    })
    tempfile.tempdir = app.extensions["ssddr_storage"].name
    server = create_server(app, host="127.0.0.1", port=0, threads=8, connection_limit=128,
                           inbuf_overflow=65536, outbuf_overflow=262144,
                           max_request_body_size=app.config["MAX_CONTENT_LENGTH"])

    @app.get("/cpu")
    def cpu():
        seconds = sum(sum(resource.getrusage(kind)[:2]) for kind in (0, -1))
        for child in psutil.Process().children():
            seconds += sum(child.cpu_times()[:2])
        return dict(seconds=seconds)

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(server.effective_port, flush=True)
    server.run()


class Client:
    def __init__(self, base, codes):
        self.base = base
        self.codes = codes
        self.client = requests.Session()
        self.client.trust_env = False
        page = self.request("GET", "/").text
        self.client.headers["X-CSRF-Token"] = re.search('data-csrf="([0-9a-f]+)"', page)[1]
        self.items = []

    def request(self, method, path, **kwargs):
        response = self.client.request(method, self.base + path, timeout=30, **kwargs)
        self.codes.append(response.status_code)
        response.raise_for_status()
        return response

    def add(self, data, name):
        entry = self.request("POST", "/review", files={"archive": (name + ".tar.bz2", data)},
                             data={"mode": "frequency-switch", "table_calibration": "off"}).json()["entry"]
        self.items.append(dict(id=entry["id"], revision=entry["revision"]))

    def submit(self, barrier):
        barrier.wait(timeout=30)
        self.request("POST", "/review/automation", json=dict(id="benchmark", entries=self.items))

    def wait(self):
        cursor = 0
        updates = []
        while True:
            batch = self.request("GET", f"/review/automation?id=benchmark&since={cursor}").json()["batch"]
            cursor = batch["cursor"]
            updates.extend(batch["updates"])
            if batch["done"]:
                assert len(updates) == batch["completed"] == len(self.items), updates[-1]
                assert all(item["entry"]["export_current"] for item in updates)
                self.finished = monotonic()
                self.cpu = self.request("GET", "/cpu").json()["seconds"]
                return updates
            sleep(.12)

    def verify(self):
        collection = self.request("GET", "/review/fits.zip").json()
        response = self.request("POST", "/review/fits.zip", json=collection)
        with ZipFile(BytesIO(response.content)) as archive:
            assert len(archive.namelist()) == len(self.items) and archive.testzip() is None

    def manual(self):
        item, = self.items
        url = "/review/" + item["id"]
        self.request("POST", url + "/open", json=item)
        while True:
            response = self.request("GET", url + "/open")
            if response.status_code == 200:
                state = response.json()["state"]
                break
            sleep(.1)

        def preview():
            self.request("POST", url + "/preview", json=dict(revision=state["revision"], pol="LHC",
                         pair=state["pairs"][1]["id"], view="scan", parts=["scan"]))
        return preview


def monitor(pid, root, stop, peaks):
    server = psutil.Process(pid)
    while not stop.is_set():
        rss, blocks, seen = 0, 0, set()
        for proc in [server, *server.children(recursive=True)]:
            try:
                rss += proc.memory_info().rss
                for fd in Path(f"/proc/{proc.pid}/fd").iterdir():
                    try:
                        if os.readlink(fd).endswith(" (deleted)") and os.readlink(fd).startswith(root):
                            stat = fd.stat()
                            if stat.st_ino not in seen:
                                blocks += stat.st_blocks
                                seen.add(stat.st_ino)
                    except OSError:
                        continue
            except (psutil.Error, OSError):
                pass
        for parent, _, files in os.walk(root):
            for name in files:
                try:
                    stat = (Path(parent) / name).stat()
                except FileNotFoundError:
                    continue
                if stat.st_ino not in seen:
                    blocks += stat.st_blocks
                    seen.add(stat.st_ino)
        peaks["rss"] = max(peaks["rss"], rss)
        peaks["disk"] = max(peaks["disk"], blocks * 512)
        if rss > 5 * 1024**3 or psutil.virtual_memory().available < 4 * 1024**3 or psutil.disk_usage(root).free < 5 * 1024**3:
            server.terminate()
            raise RuntimeError("Resource pressure")
        stop.wait(.1)


def measure(args, sessions, count, root, server):
    base = "http://127.0.0.1:" + server.stdout.readline().strip()
    codes, peaks, stop = [], dict(rss=0, disk=0), Event()
    watcher = Thread(target=monitor, args=(server.pid, root, stop, peaks), daemon=True)
    watcher.start()
    data = args.archive.read_bytes()
    manual = Client(base, codes)
    manual.add(data, "interactive")
    preview = manual.manual()
    clients = [Client(base, codes) for _ in range(sessions)]
    upload = monotonic()
    for client in clients:
        for i in range(count):
            client.add(data, str(i))
    uploaded = monotonic() - upload
    print(sessions, count, "admitted", uploaded, flush=True)
    latency = []
    barrier = Barrier(sessions)
    with ThreadPoolExecutor(max_workers=sessions) as pool:
        cpu = manual.request("GET", "/cpu").json()["seconds"]
        start = monotonic()
        tasks = [pool.submit(client.submit, barrier) for client in clients]
        for task in tasks:
            task.result()
        tasks = [pool.submit(client.wait) for client in clients]
        while not all(task.done() for task in tasks):
            sleep(.35 if not latency else 1)
            if all(task.done() for task in tasks):
                break
            t = monotonic()
            try:
                preview()
            except requests.HTTPError as error:
                if error.response.status_code != 409:
                    raise
                preview()
            latency.append(monotonic() - t)
        results = [item["timings"] for task in tasks for item in task.result()]
        # The client polling loop can overlap a manual preview. Use timestamp
        # of final poll for wall time (recorded by wait below).
        elapsed = max(client.finished for client in clients) - start
        seconds = max(client.cpu for client in clients) - cpu
    for client in clients:
        client.verify()
    stop.set()
    watcher.join()
    record = dict(sessions=sessions, count=count, upload=uploaded, elapsed=elapsed,
                  per_minute=60 * len(results) / elapsed, cpu_percent=100 * seconds / elapsed,
                  latency=latency, samples=results, peaks=peaks, codes=Counter(codes))
    (args.output / f"{sessions}-{count}.json").write_text(json.dumps(record))
    print("verified", sessions, count, elapsed, peaks, Counter(codes), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--astronomy", required=True, type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--cases", nargs="+", default=["1", "10", "200", "15x1"])
    args = parser.parse_args()
    if args.root:
        return serve(args)
    args.output.mkdir(parents=True, exist_ok=True)
    for case in args.cases:
        sessions, count = (15, 1) if case == "15x1" else (1, int(case))
        with tempfile.TemporaryDirectory(dir=args.output) as root:
            server = subprocess.Popen([sys.executable, __file__, "--root", str(Path(root).resolve()),
                                       "--astronomy", str(args.astronomy.resolve())], stdout=subprocess.PIPE, text=True)
            try:
                measure(args, sessions, count, root, server)
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    main()
