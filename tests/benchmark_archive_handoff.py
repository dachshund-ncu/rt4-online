"""Loopback Firefox measurements of SSDDR product handoff, isolated per size."""

import argparse
from hashlib import sha256
import json
from multiprocessing import get_context
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from unittest.mock import patch

from waitress import create_server

from browser_archive import switch_frame
from browser_archive_handoff import G30
from browser_refresh import RAW, browser_session
from browser_smoke import wait_for
from rt4_simple_fits_viewer import archive_import, archive_live, archive_pilot, create_app
from rt4_simple_fits_viewer.ssddr import create_app as reducer, review_routes


def finalize(tmp, astronomy):
    app = reducer(astronomy_dir=astronomy, config=dict(SSDDR_CALIBRATION_REFRESH=False,
                  SSDDR_WORKSPACE_DIR=tmp / "raw", SSDDR_CALIBRATION_CACHE_DIR=tmp / "tables"))
    client = app.test_client()
    headers = {"X-CSRF-Token": re.search('data-csrf="([^"]+)"', client.get("/").text)[1]}
    with RAW.open("rb") as stream:
        entry = client.post("/review", headers=headers, data=dict(
            archive=(stream, RAW.name), mode="frequency-switch", table_calibration="off")).json["entry"]
    selection = [dict(id=entry["id"], revision=entry["revision"])]
    client.post("/review/automation", headers=headers, json=dict(id="capacity", entries=selection))
    for _ in range(600):
        batch = client.get("/review/automation?id=capacity&since=0", headers=headers).json["batch"]
        if batch["done"]:
            break
        sleep(.1)
    assert batch["completed"] == 1
    result, = (tmp / "raw").glob("*/review-*/result.fits")
    copyfile(result, tmp / "product.fits")
    app.extensions["ssddr_storage"].cleanup()
    return batch["updates"][-1]["entry"]


def server(tmp, product, outline, count, pipe):
    # Repeated real bytes with distinct, session-owned identities and current
    # tokens exercise intake capacity without fabricating scientific metadata.
    seeded = []

    class SeededReviews(review_routes.Reviews):
        def outlines(self, owner):
            if not self.entries:
                for i in range(count):
                    with self.upload(owner) as admitted:
                        assert admitted
                        directory = self.directory / f"copy-{i}"
                        directory.mkdir()
                        copyfile(product, directory / "result.fits")
                        key = self.publish(directory, owner, RAW.name, "frequency-switch", False)["id"]
                        with self.current(owner, key) as entry:
                            entry.revision = outline["revision"]
                            entry.metadata = {k: outline[k] for k in (
                                "source", "mjd", "utc", "completed", "calibrated", "calibration_warnings", "stage")}
                            entry.download_token(900)
                            seeded.append(entry)
            return super().outlines(owner)

    index = tmp / "state/index.zip"
    with patch.object(review_routes, "Reviews", SeededReviews):
        app = create_app(config=dict(ARCHIVE_ROOT=tmp / "live", ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True,
                         INTEGRATED=True, ARCHIVE_ALLOW_UPLOADS=True, SSDDR_CALIBRATION_REFRESH=False,
                         SSDDR_WORKSPACE_DIR=tmp / "work", SSDDR_CALIBRATION_CACHE_DIR=tmp / "tables"))
    peak = 0
    publications = 0
    stage_file = archive_pilot.stage_file
    reads = 0
    publish = archive_live.publish
    link = archive_import.link

    def sample(extra=0):
        nonlocal peak
        size = sum(p.stat().st_blocks * 512 for p in index.parent.rglob("*") if p != index and p.is_file())
        peak = max(peak, size + extra)

    def capture_validation(*args, **kwargs):
        nonlocal reads
        path = stage_file(*args, **kwargs)
        reads += 1
        if reads == count:
            sample()
        return path

    def capture(*args):
        nonlocal publications
        publish(*args)
        publications += 1
        sample()

    def before_link(root, fd, record, committed):
        sample(os.fstat(fd).st_blocks * 512)
        link(root, fd, record, committed)

    archive_pilot.stage_file = capture_validation
    archive_live.publish = capture
    archive_import.link = before_link
    http = create_server(app, host="127.0.0.1", port=0, threads=6)
    Thread(target=http.run, daemon=True).start()
    pipe.send(http.effective_port)
    pipe.recv()
    sample()
    paths = list(index.parent.glob("index.zip.imports/batch-*/*/*.fits"))
    digest = sha256(product.read_bytes()).digest()
    assert len(paths) == count and all(sha256(p.read_bytes()).digest() == digest for p in paths)
    pipe.send(True)
    pipe.recv()
    rss = re.search(r"VmHWM:\s+(\d+)", Path("/proc/self/status").read_text())
    pipe.send(dict(peak_rss_mib=int(rss[1]) / 1024,
                   scratch_mib=peak / 2**20, publications=publications))
    if count == 20:
        # Force expiry after measuring and leave the outstanding browser
        # references intact. The failed retry must not affect the staged copy.
        for entry in seeded:
            entry.download_deadline = 0
        pipe.send("expired")
        pipe.recv()
        assert all(sha256(p.read_bytes()).digest() == digest for p in paths)
        pipe.send("intact")
    app.extensions["imports"].close()
    app.extensions["ssddr"].extensions["ssddr_storage"].cleanup()


OBSERVE = """
const m = parent.metrics = {count: 0, posts: 0, reductionRequests: 0};
for (const w of [window, parent]) {
    const send = w.fetch;
    w.fetch = async (url, opts) => {
        if (opts?.method === 'POST' && w === window) {
            if (!String(url).endsWith('/review/archive')) m.reductionRequests++;
            if (!(opts.body instanceof URLSearchParams)) throw Error('Expected references');
            m.posts++;
            m.bytes = opts.body.toString().length;
        }
        const response = await send.call(w, url, opts);
        const decode = response.json.bind(response);
        response.json = async () => {
            const data = await decode();
            if (data.staged) {
                m.reference = data.reference_seconds;
                m.staging = data.staging_seconds;
                m.validation = data.validation_seconds;
            }
            if (data.rows) {
                m.count = data.rows.length;
                m.status = [...new Set(data.rows.map(row => row.status))];
                m.lookup = data.lookup_seconds;
                const start = parent.performance.now();
                parent.requestAnimationFrame(() => parent.requestAnimationFrame(() => {
                    m.review = (parent.performance.now() - m.start) / 1000;
                    m.render = (parent.performance.now() - start) / 1000;
                }));
            }
            if (data.committed) m.publication = data.seconds;
            return data;
        };
        return response;
    };
}
m.start = parent.performance.now();
document.querySelector('#archive-reduced').click();
"""


def measure(tmp, product, outline, count):
    ctx = get_context("spawn")
    pipe, child = ctx.Pipe()
    worker = ctx.Process(target=server, args=(tmp, product, outline, count, child))
    worker.start()
    child.close()
    try:
        port = pipe.recv()
        with browser_session(tmp) as browser:
            browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{port}/#ssddr")
            switch_frame(browser, "ssddr")
            browser.until("return !!document.querySelector('#archive-reduced:enabled')", "No products")
            browser.js(OBSERVE)
            browser.command("WebDriver:SwitchToParentFrame")
            wait_for(lambda: browser.js("return window.metrics?.review"), "No review", timeout=60)
            metrics = browser.js("return window.metrics")
            assert metrics["posts"] == 1 and not metrics["reductionRequests"] and metrics["count"] == count
            assert metrics["status"] == (["Ready"] if count == 1 else ["Duplicate"]), metrics
            pipe.send("staged")
            assert pipe.recv()
            if count == 1:
                browser.click("#import-all")
                browser.click("#import-commit")
                browser.until("return !!window.metrics.publication", "No publication")
                metrics = browser.js("return window.metrics")
                assert (tmp / "live" / G30 / "g30p398_575259877.fits").read_bytes() == product.read_bytes()
            pipe.send("done")
            metrics.update(pipe.recv())
            assert metrics["publications"] == int(count == 1)
            print(json.dumps(metrics), flush=True)
            if count == 20:
                assert pipe.recv() == "expired"
                browser.click("#import-keep")
                browser.click('[href="#ssddr"]')
                switch_frame(browser, "ssddr")
                browser.click("#archive-reduced")
                browser.until("""return document.querySelector('#status').textContent.includes('expired') &&
                    document.querySelector('#archive-reduced').disabled && parent.location.hash === '#ssddr'""",
                    "Expiry failed")
                pipe.send("verify")
                assert pipe.recv() == "intact"
    finally:
        worker.join(timeout=3)
        if worker.is_alive():
            worker.terminate()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--astronomy", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        base = Path(work)
        outline = finalize(base, args.astronomy)
        for count in (1, 20, 200):
            tmp = base / str(count)
            band = tmp / "live" / G30
            band.mkdir(parents=True)
            seed = "g30p398_57354543_AVR.fits"
            copyfile(args.archive / G30 / seed, band / seed)
            (tmp / "state").mkdir(mode=0o700)
            archive_live.refresh(tmp / "live", tmp / "state/index.zip")
            measure(tmp, base / "product.fits", outline, count)
