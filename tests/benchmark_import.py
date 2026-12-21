"""Loopback HTTP import benchmark against a fresh private full archive copy."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from io import BytesIO
import json
from multiprocessing import get_context
import os
from pathlib import Path
import re
import resource
import shutil
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import perf_counter
from zipfile import ZipFile

from astropy.io import fits
from waitress import create_server

from rt4_online import archive_import, archive_live, archive_staging, create_app

BAND = Path("107.29+5.64/m_band")
MIB = 1024 ** 2


def server(root, index, pipe, max_files=3000, replacements=False):
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(soft, 256), hard))
    app = create_app(config=dict(
        INTEGRATED=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True,
        ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=replacements, ARCHIVE_MAX_UPLOAD_FILES=max_files, SSDDR_CALIBRATION_REFRESH=False,
        SSDDR_WORKSPACE_DIR=index.parent / "work", SSDDR_CALIBRATION_CACHE_DIR=index.parent / "cache"))
    staging = app.extensions["imports"]
    http = create_server(app, host="127.0.0.1", port=0, threads=6)
    reads = []
    ingress = []
    validation = []
    anonymous = 0
    max_anonymous = 0
    publications = 0
    captured = []
    read = archive_live.read_observation
    validate = archive_staging.validate
    prepare = archive_import.prepare
    publish = archive_live.publish
    link = archive_import.link

    def observe_link(root, fd, record, committed):
        nonlocal anonymous
        link(root, fd, record, committed)
        anonymous -= os.fstat(fd).st_blocks * 512

    def observe_read(folder, path, *args, **kw):
        reads.append(str(path))
        return read(folder, path, *args, **kw)

    def observe_upload(*args):
        start = perf_counter()
        row, seconds = validate(*args)
        ingress.append(perf_counter() - start - seconds)
        validation.append(seconds)
        return row, seconds

    def observe_prepare(*args):
        nonlocal anonymous, max_anonymous
        fd, record = prepare(*args)
        anonymous += os.fstat(fd).st_blocks * 512
        max_anonymous = max(max_anonymous, anonymous)
        return fd, record

    def observe_zip(*args):
        nonlocal publications
        publications += 1
        publish(*args)
        captured.append(scratch())

    def scratch():
        total = 0
        for path in index.parent.rglob("*"):
            try:
                if path not in (index, index.with_name(index.name + ".history")) and path.is_file() and not path.is_symlink():
                    total += path.stat().st_blocks * 512
            except FileNotFoundError:
                continue
        return total

    archive_live.read_observation = observe_read
    archive_staging.validate = observe_upload
    archive_import.prepare = observe_prepare
    archive_live.publish = observe_zip
    archive_import.link = observe_link
    Thread(target=http.run, daemon=True).start()
    pipe.send(http.effective_port)
    while pipe.recv() == "sample":
        pipe.send(scratch())
    pipe.send(dict(reads=reads, ingress=sum(ingress), peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                   zip_peak=max(captured, default=0), publications=publications,
                   validation=sum(validation), max_anonymous=max_anonymous / MIB))
    staging.close()
    app.extensions["ssddr"].extensions["ssddr_storage"].cleanup()


class Session:
    def __init__(self, port):
        self.port = port
        self.headers = {}
        self.errors = []
        self.call("/", "GET")
        self.base = "/archive/imports"
        self.base += "/" + self.call(self.base, "POST")["batch"]

    def call(self, path, method, data=None, **headers):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=90)
        try:
            conn.request(method, path, data, {**self.headers, **headers})
            response = conn.getresponse()
            raw = response.read()
            if path == "/":
                self.headers = {"Cookie": response.getheader("Set-Cookie").partition(";")[0],
                                "X-CSRF-Token": re.search(rb'data-csrf="(\w+)"', raw)[1].decode()}
                return
            if response.status >= 400:
                self.errors.append(response.status)
            return json.loads(raw) if raw else {}
        finally:
            conn.close()

    def add(self, item):
        name, raw = item
        result = self.call(self.base + "/files", "POST", raw,
                           **{"Content-Type": "application/octet-stream", "X-FITS-Name": name})
        return result["validation_seconds"]

    def review(self):
        result = self.call(self.base, "GET")
        self.ids = [r["id"] for r in result["rows"] if r["status"] == "Ready"]
        self.revision = result["revision"]
        return Counter(r["status"] for r in result["rows"]), result["lookup_seconds"]

    def confirm(self):
        data = json.dumps(dict(confirm="import", selected=self.ids, revision=self.revision))
        return self.call(self.base + "/confirm", "POST", data, **{"Content-Type": "application/json"})


def measure(root, index, batches):
    ctx = get_context("spawn")
    pipe, child = ctx.Pipe()
    worker = ctx.Process(target=server, args=(root, index, child))
    worker.start()
    child.close()
    try:
        users = [Session(pipe.recv())]
        if len(batches) > 1:
            users.append(Session(users[0].port))
        start = perf_counter()

        def run(pair):
            user, files = pair
            with ThreadPoolExecutor(2) as pool:
                validation = sum(pool.map(user.add, files))
            upload = perf_counter() - start
            counts, lookup = user.review()
            return dict(upload=upload, validation=validation, lookup=lookup,
                        ready=perf_counter() - start, counts=counts)

        def commit(user):
            barrier.wait()
            result = user.confirm()
            if "error" in result:
                assert result["code"] in ("archive_busy", "import_stale"), result
                return result["code"]
            return {k: result[k] for k in ("seconds", "index_seconds")}

        with ThreadPoolExecutor(2) as pool:
            measurements = list(pool.map(run, zip(users, batches)))
            pipe.send("sample")
            disk = pipe.recv()
            barrier = Barrier(len(users))
            if users[0].ids:
                publications = list(pool.map(commit, users))
            else:
                publications = []
            if len(users) == 2:
                loser = users[next(i for i, v in enumerate(publications) if isinstance(v, str))]
                counts, lookup = loser.review()
                assert counts == {"Duplicate": 10, "Ready": 10}
                barrier = Barrier(1)
                publications.extend([dict(recheck=lookup), commit(loser)])
        pipe.send("done")
        metrics = pipe.recv()
        reads = metrics.pop("reads")
        names = {name for files in batches for name, _ in files}
        assert all(Path(path).name in names for path in reads)
        assert len(reads) == sum(m["counts"]["Ready"] for m in measurements) - (10 if len(users) == 2 else 0)
        metrics.update(files_read=len(reads), disk_mib=max(disk, metrics.pop("zip_peak")) / MIB,
                       errors=[e for u in users for e in u.errors])
        print(json.dumps(dict(metrics, clients=measurements, publications=publications)), flush=True)
    finally:
        worker.join(timeout=3)
        if worker.is_alive():
            worker.terminate()
            worker.join()


def benchmark(tmp):
    root, index = tmp / "copy", tmp / "state/index.zip"
    assert root.resolve() == root and (root / BAND).resolve() == root / BAND
    with ZipFile(index) as zipped:
        cache = json.loads(zipped.read("cache.json"))
    times = Counter(r["row"].get("mjd_utc") for name, r in cache.items() if name.startswith(str(BAND)))
    hashes = Counter(r["row"].get("sha256") for r in cache.values())
    flags = (root / BAND / "flagged_obs.dat").read_text().splitlines()
    chosen = [Path(name) for name, item in cache.items() if Path(name).parent == BAND and not item["row"]["reasons"]
              and times[item["row"]["mjd_utc"]] == hashes[item["row"]["sha256"]] == 1
              and name.endswith("_AVR.fits") and Path(name).name not in flags][:262]
    assert len(chosen) == 262
    incoming = [(p.name, (root / p).read_bytes()) for p in chosen]
    holdout = tmp / "holdout"
    holdout.mkdir()
    for path in chosen[:261]:
        (root / path).rename(holdout / path.name)
    del cache
    print(archive_live.refresh(root, index), flush=True)
    with fits.open(BytesIO(incoming[-1][1])) as hdus:
        hdus[1].header["CALIB"] = 3.2
        output = BytesIO()
        hdus.writeto(output)
    mixed = incoming[221:231] + incoming[:8] + [(incoming[0][0], incoming[231][1]),
                                                ("modified.fits", output.getvalue())]
    for test in ([incoming[:1]], [incoming[1:21]], [incoming[21:221]], [incoming[:200]], [mixed],
                 [incoming[231:251], incoming[241:261]]):
        measure(root, index, test)
    assert all((root / BAND / name).read_bytes() == raw for name, raw in incoming)
    assert not archive_live.refresh(root, index)["published"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work).resolve()
        shutil.copytree(args.archive, tmp / "copy", symlinks=True)
        (tmp / "state").mkdir(mode=0o700)
        archive_live.refresh(tmp / "copy", tmp / "state/index.zip")
        benchmark(tmp)
