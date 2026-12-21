"""Measure live catalogue and union opens on a private copy of a clean published index."""

import argparse
from collections import Counter, defaultdict
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter
from zipfile import ZipFile

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum
import numpy as np
from waitress import create_server

from browser_archive import switch_frame
from browser_refresh import browser_session
from browser_smoke import PLOTS_READY, wait_for
from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.archive import ArchiveFile, SOURCE, catalogue_sources
from rt4_online.flags import exclusions
from science_response import decode
from test_archive import open_request


def audit(root, index):
    """Count literal unit declarations independently of the timed catalogue path."""
    from rt4_online.transitions import published_registry

    folders = [p for p in root.iterdir() if not p.is_symlink() and p.is_dir()]
    bands = [p for folder in folders for p in folder.iterdir() if not p.is_symlink() and p.is_dir()]
    with ZipFile(index) as zipped:
        info = json.loads(zipped.read("index.json"))
        assert str(root) == info["root"]
        registered = {rule.sub_cat for rule in published_registry(info).lines.values()}
        print("Physical sources", len(folders), "Galactic", sum(bool(SOURCE.fullmatch(p.name)) for p in folders))
        print("Registered bands", Counter(p.name for p in bands if p.name in registered))
        review = json.loads(zipped.read("review.json"))
        print("Review combinations", Counter(tuple(row["reasons"]) for row in review["files"]))
        declared = Counter()
        by_collection = defaultdict(set)
        for key, summary in info["datasets"].items():
            entry = json.loads(zipped.read(f"datasets/{key}.json"))
            for row in entry["observations"]:
                units = unit_cards(root, row)
                by_collection[summary["band"], summary["transition"]].add(units)
                declared[units] += 1
        print("Eligible unit cards", declared, "mixed collections", sum(len(v) > 1 for v in by_collection.values()))
        for row in review["files"]:
            declared[unit_cards(root, row)] += 1
        print("All unit cards", declared)


def unit_cards(root, row):
    member = ArchiveFile(root, Path(row["path"]), row["size_bytes"], row["sha256"])
    with member._open() as stream, FITS(f"/proc/self/fd/{stream.fileno()}", mode="r") as hdus:
        header = hdus[1].read_header()
        return tuple(header.get(key) for key in ("TUNIT1", "TUNIT2", "BUNIT"))


def measure(root, index, work):
    with ZipFile(index) as z:
        info = json.loads(z.read("index.json"))
        groups = defaultdict(list)
        for key, entry in info["datasets"].items():
            groups[entry["band"], entry["transition"]].append(key)
        multiple = [ids for ids in groups.values() if len(ids) > 1]
        ids = max(multiple, key=lambda group: sum(info["datasets"][key]["observation_count"] for key in group))
        entries = [json.loads(z.read(f"datasets/{key}.json")) for key in ids]
        label = entries[0]["object"]
        print("Index", info["stats"], flush=True)
        print("Collections", len(groups), "multiple", len(multiple), "affected",
              sum(info["datasets"][key]["observation_count"] for group in multiple for key in group))
    started = perf_counter()
    app = create_app(config=dict(
        INTEGRATED=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True,
        SSDDR_CALIBRATION_REFRESH=False, SSDDR_WORKSPACE_DIR=work / "work", SSDDR_CALIBRATION_CACHE_DIR=work / "cache"))
    client = app.test_client()
    choices, _ = app.extensions["archive"].snapshot()
    rows = catalogue_sources(choices)
    print("Cold app + index + groups (s)", perf_counter() - started, "sources", len(rows))
    render = []
    for _ in range(5):
        start = perf_counter()
        response = client.get("/archive")
        assert response.status_code == 200
        render.append(perf_counter() - start)
    print("Catalogue response median (ms)", median(render) * 1000, "bytes", len(response.data))
    start = perf_counter()
    response = open_request(client, ids)
    assert response.status_code == 200, response.text
    print("Open POST (s)", perf_counter() - start, "OBJECTs", [entry["object"] for entry in entries])
    with client.session_transaction() as state:
        active = app.extensions["workspaces"].current(state["workspace"], None)
    url = f"/api/datasets/{active.dataset.id}/revisions/{active.revision}"
    manifest = client.get(url).json
    live = []
    total = 0
    for entry in entries:
        names = exclusions(BytesIO((root / entry["flag_file"]["path"]).read_bytes())) if "flag_file" in entry else set()
        total += len(entry["observations"])
        live.extend(row for row in entry["observations"] if Path(row["path"]).name not in names)
    live.sort(key=lambda row: (row["mjd_utc"], row["path"]))
    assert len(live) == len(manifest["observations"])
    assert total - len(live) == len(active.flags.archived)
    print("Source", manifest["archive_source"], "total", total, "active", len(live))
    direct = [FitsSpectrum(str(root / row["path"])) for row in live]
    for row, item, spectrum in zip(live, manifest["observations"], direct, strict=True):
        assert item["source"] == row["header"]["OBJECT"] == spectrum.sourcename
        assert item["filename"] == Path(row["path"]).name
        assert item["mjd"] == row["mjd_utc"] == spectrum.mjd
    for pol, field in SAMPLE_ARRAYS.items():
        with client.get(manifest["dynamic_url"], query_string=dict(pol=pol, layout="native")) as response:
            data = decode(response)["data"]
        assert data["observation_ids"] == [r["id"] for r in manifest["observations"]]
        expected = np.concatenate([getattr(s, field) for s in direct])
        np.testing.assert_array_equal(data["velocity"], np.concatenate([s.velocity_table for s in direct]))
        np.testing.assert_array_equal(data["mjd"], [s.mjd for s in direct])
        np.testing.assert_array_equal(data["channel_counts"], [len(s.velocity_table) for s in direct])
        np.testing.assert_array_equal(np.isnan(data["amplitude"]), np.isnan(expected))
        np.testing.assert_array_equal(data["amplitude"], expected)
        print(pol, "exact", len(expected), flush=True)
    del direct
    server = create_server(app, host="127.0.0.1", port=0)
    Thread(target=server.run, daemon=True).start()
    try:
        with browser_session(work) as browser:
            browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{server.effective_port}/")
            samples = browser.js("""
                const search = document.querySelector('#archive-search');
                const times = [];
                for (let i=0; i<31; i++) {
                    search.value = '';
                    search.dispatchEvent(new Event('input'));
                    search.value = arguments[0];
                    const start = performance.now();
                    search.dispatchEvent(new Event('input'));
                    document.querySelector('#archive-union').getBoundingClientRect();
                    times.push(performance.now()-start);
                }
                return times;
            """, label.upper())
            print("Source search + selection + layout median (ms)", median(samples))
            assert browser.js("return document.querySelectorAll('#archive-aliases :checked').length") == len(ids)
            start = perf_counter()
            browser.click("#archive-form button")
            wait_for(lambda: browser.js("return location.hash === '#viewer'"), "No viewer", timeout=90)
            switch_frame(browser, "viewer")
            wait_for(lambda: browser.js(PLOTS_READY), "No plots", timeout=90)
            print("Click to linked plots (s)", perf_counter() - start)
            assert browser.js("return document.querySelector('#observation-options').length") == len(live)
    finally:
        server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--inventory", action="store_true", help="Audit readable extension headers instead of timing opens")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        index = copyfile(args.index, work / "index.zip")
        if args.inventory:
            audit(args.root, index)
        else:
            measure(args.root, index, work)
