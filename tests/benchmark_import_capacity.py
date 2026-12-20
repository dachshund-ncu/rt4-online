"""Measure single-operation G107 capacity in Firefox against a disposable live archive."""

import argparse
from collections import Counter
import json
from multiprocessing import get_context
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from astropy.io import fits

from benchmark_import import BAND, MIB, server
from browser_refresh import browser_session
from browser_smoke import wait_for
from rt4_simple_fits_viewer.archive_live import refresh


# Observe the real UI. Only timings and aggregate counts cross the Marionette socket.
OBSERVE = """
const m = window.measurement = {lookup: 0, errors: [], previews: 0, xhr: 0, active: 0, maxActive: 0};
const input = document.getElementById("import-picker");
const begin = () => { m.start = performance.now(); };
input.addEventListener("change", begin, true);
document.getElementById("import-drop").addEventListener("drop", begin, true);
const send = XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.send = function(...args) {
    m.maxActive = Math.max(m.maxActive, ++m.active);
    this.addEventListener("loadend", () => {
        m.active--;
        m.xhr++;
        m.uploadEnd = performance.now();
        if (this.status !== 200) m.errors.push(this.status);
    }, {capture: true});
    return send.apply(this, args);
};
const decode = Response.prototype.json;
Response.prototype.json = async function(...args) {
    const data = await decode.apply(this, args);
    if (!this.ok) m.errors.push(this.status);
    m.lookup += data.lookup_seconds || 0;
    if ("duplicates" in data) {
        m.previews++;
        m.lastDuplicates = data.duplicates;
    }
    if (data.rows?.length) {
        m.counts = {};
        for (const r of data.rows) m.counts[r.status] = (m.counts[r.status] || 0) + 1;
        const start = performance.now();
        requestAnimationFrame(() => requestAnimationFrame(() => {
            m.render = (performance.now() - start) / 1000;
            m.ready = (performance.now() - m.start) / 1000;
            m.upload = (m.uploadEnd - m.start) / 1000;
        }));
    }
    if (data.committed) {
        m.committed = data.committed.length;
        m.publication = data.seconds;
        m.index = data.index_seconds;
    }
    return data;
};
"""


def submit(browser, files, drop):
    if drop:
        browser.js("""
            const picker = document.createElement('input');
            picker.type = 'file';
            picker.id = 'drop-source';
            picker.multiple = true;
            document.querySelector('#import-drop').append(picker);
        """)
    selector = "#drop-source" if drop else "#import-picker"
    browser.command("WebDriver:ElementSendKeys", id=browser.element(selector), text="\n".join(map(str, files)))
    if drop:
        browser.js("""
            const transfer = new DataTransfer();
            for (const file of document.querySelector('#drop-source').files) transfer.items.add(file);
            document.querySelector('#import-drop').dispatchEvent(
                new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
        """)


def measure(tmp, root, index, files, expected, drop=False):
    ctx = get_context("spawn")
    pipe, child = ctx.Pipe()
    worker = ctx.Process(target=server, args=(root, index, child))
    worker.start()
    child.close()
    try:
        port = pipe.recv()
        with TemporaryDirectory(dir=tmp) as profile, browser_session(Path(profile)) as browser:
            browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{port}/")
            browser.click("#add-observations")
            browser.until("return !document.querySelector('#import-picker').disabled", "Cannot start import")
            browser.js(OBSERVE)
            submit(browser, files, drop)
            try:
                wait_for(lambda: browser.js("return window.measurement.ready"), "No review", timeout=360)
                metrics = browser.js("return window.measurement")
                assert metrics["counts"] == expected, metrics
                assert metrics["xhr"] == len(files) and metrics["maxActive"] <= 2
                assert metrics["previews"] == (len(files) - 1) // 50 and not metrics["errors"]
                assert browser.js("return document.querySelectorAll('#import-list tbody tr').length") <= 50
                if len(files) > 50:
                    browser.click("#import-next")
                    assert "Page 2 " in browser.js("return document.querySelector('#import-page').textContent")
                    browser.click("#import-prev")
                pipe.send("sample")
                disk = pipe.recv()
                if expected.get("Ready"):
                    browser.click("#import-select")
                    browser.click("#import-chosen")
                    browser.click("#import-commit")
                    wait_for(lambda: browser.js("return window.measurement.committed"), "Import failed", timeout=240)
                    metrics = browser.js("return window.measurement")
                    assert metrics["committed"] == expected["Ready"] and not metrics["errors"], metrics
                else:
                    assert browser.js("return document.querySelector('#import-all').disabled")
                    browser.click("#import-cancel")
                    browser.until("return !document.querySelector('#archive-import').open", "Cancellation failed")
            except Exception:
                print(browser.js("""return [window.measurement, ...['count','transfer','message','error'].map(
                    id => document.getElementById('import-'+id).textContent)]"""), flush=True)
                raise
            pipe.send("done")
            result = pipe.recv()
            reads = result.pop("reads")
            assert len(reads) == expected.get("Ready", 0)
            assert result["publications"] == int(bool(reads))
            assert {Path(path).name for path in reads} == {p.name for p in files[:len(reads)]}
            result.update(files_read=len(reads), disk_mib=max(disk, result.pop("zip_peak")) / MIB)
            print(json.dumps(dict(result, browser=metrics, drop=drop)), flush=True)
    finally:
        worker.join(timeout=3)
        if worker.is_alive():
            worker.terminate()
            worker.join()


def benchmark(tmp):
    root, index = tmp / "copy", tmp / "state/index.zip"
    band = root / BAND
    assert root.resolve() == root and band.resolve() == band
    with ZipFile(index) as zipped:
        cache = json.loads(zipped.read("cache.json"))
    times = Counter(r["row"].get("mjd_utc") for name, r in cache.items() if name.startswith(str(BAND)))
    hashes = Counter(r["row"].get("sha256") for r in cache.values())
    flags = (band / "flagged_obs.dat").read_text().splitlines()
    chosen = [Path(name).name for name, item in cache.items()
              if Path(name).parent == BAND and not item["row"]["reasons"]
              and item["row"]["header"]["OBJECT"] == "g107p29" and name.endswith(".fits")
              and times[item["row"]["mjd_utc"]] == hashes[item["row"]["sha256"]] == 1
              and Path(name).name not in flags][:3000]
    del cache
    assert len(chosen) == 3000
    inputs = tmp / "g107"
    inputs.mkdir()
    files = [Path(shutil.copyfile(band / name, inputs / name)) for name in chosen]

    def case(batch, expected, drop=False):
        held = batch[:expected.get("Ready", 0)]
        print("Preparing", expected, flush=True)
        with TemporaryDirectory(dir=tmp) as heldout:
            for file in held:
                (band / file.name).rename(Path(heldout) / file.name)
            assert refresh(root, index)["removed"] == len(held)
            measure(tmp, root, index, batch, expected, drop)
            assert all((band / p.name).read_bytes() == p.read_bytes() for p in files)

    for size in (1, 200, 1000, 3000):
        case(files[:size], {"Ready": size})
    case(files, {"Duplicate": 3000}, drop=True)
    changed = tmp / "modified"
    changed.mkdir()
    mixed = files[:2000]
    for i, original in enumerate(files[2000:]):
        path = changed / (original.name if i < 500 else f"reduced-{i}.fits")
        with fits.open(original) as hdus:
            hdus[1].header["CALIB"] = 3.2
            hdus.writeto(path)
        mixed.append(path)
    case(mixed, {"Ready": 1000, "Duplicate": 1000, "Filename conflict": 500, "Possible re-reduction": 500})
    assert not refresh(root, index)["published"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work).resolve()
        shutil.copytree(args.archive, tmp / "copy", symlinks=True)
        (tmp / "state").mkdir(mode=0o700)
        refresh(tmp / "copy", tmp / "state/index.zip")
        benchmark(tmp)
