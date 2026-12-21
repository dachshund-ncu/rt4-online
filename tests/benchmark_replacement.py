"""Loopback A.3 benchmark. Only private G107 copies are indexed and modified."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

from astropy.io import fits

from benchmark_import import BAND, Session, server
from rt4_online.archive_live import refresh


def measure(archive, work, count):
    root, index = work / "live", work / "index.zip"
    band = copytree(archive / BAND, root / BAND, symlinks=True)
    assert not any(path.is_symlink() for path in band.rglob("*"))
    refresh(root, index)
    with ZipFile(index) as zipped:
        info = json.loads(zipped.read("index.json"))
        dataset = next(key for key, entry in info["datasets"].items() if entry["band"] == str(BAND))
        members = json.loads(zipped.read(f"datasets/{dataset}.json"))["observations"]
    inputs = []
    for row in members[:count]:
        path = root / row["path"]
        candidate = work / path.name
        with fits.open(path) as hdus:
            hdus[0].header["VERSION"] = "A.3 benchmark"
            hdus.writeto(candidate)
        inputs.append(candidate)
    assert len(inputs) == count
    context = get_context("spawn")
    pipe, child = context.Pipe()
    worker = context.Process(target=server, args=(root, index, child, count, True))
    worker.start()
    child.close()
    try:
        session = Session(pipe.recv())

        def upload(path):
            return session.add((path.name, path.read_bytes()))

        start = perf_counter()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(upload, inputs))
        validated = perf_counter()
        review = session.call(session.base, "GET")
        ready = perf_counter()
        counts = Counter(row["status"] for row in review["rows"])
        selected = [row["id"] for row in review["rows"] if row["status"] == "Replacement available"]
        print("Review", counts, flush=True)
        request = dict(revision=review["revision"], selected=selected, confirm="replace")
        result = session.call(session.base + "/confirm", "POST", json.dumps(request),
                              **{"Content-Type": "application/json"})
        assert not session.errors and result["committed"] == selected, result.get("error")
        pipe.send("finish")
        metrics = pipe.recv()
        assert metrics["publications"] == 1 and len(metrics["reads"]) == len(selected)
    finally:
        worker.terminate()
        worker.join()
    versions = work / "index.zip.versions" / review["revision"]
    records = json.loads((versions / "manifest.json").read_bytes())["observations"]
    assert len(records) == len(selected)
    for record in records:
        raw = (versions / record["backup"]).read_bytes()
        assert sha256(raw).hexdigest() == record["previous"]["sha256"]
        assert raw == (archive / record["destination"]).read_bytes()
        assert (root / record["destination"]).read_bytes() == (work / record["incoming"]).read_bytes()
    assert not refresh(root, index)["published"]
    print(json.dumps(dict(upload_validation_s=validated-start, review_s=ready-validated, total_ready_s=ready-start,
                          publication_s=result["seconds"], incremental_s=result["index_seconds"],
                          peak_server_mib=metrics["peak_rss"], stored_bytes=sum(p.stat().st_size for p in versions.iterdir()),
                          allocated_bytes=sum(p.stat().st_blocks * 512 for p in versions.rglob("*")),
                          successful=len(records), skipped=counts["Duplicate"],
                          rejected=count-len(records)-counts["Duplicate"]), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--count", type=int, default=3000)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        measure(args.archive, Path(work), args.count)
