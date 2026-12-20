"""G107 end-to-end Firefox acceptance using a private live tree and a trusted prior generation."""

import argparse
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import fitsio

from benchmark_import import BAND, MIB, server
from benchmark_import_capacity import OBSERVE, submit
from browser_archive import switch_frame
from browser_refresh import browser_session
from browser_smoke import wait_for
from rt4_simple_fits_viewer import create_app
from rt4_simple_fits_viewer.archive_live import refresh
from rt4_simple_fits_viewer.flags import flag_records
from rt4_simple_fits_viewer.archive_pilot import dataset_id
from test_archive_write import Session


def catalogue(index):
    with ZipFile(index) as archive:
        return json.loads(archive.read("index.json"))["datasets"]


def measure(tmp, files, targets, expected, with_flags=False):
    lists, active = {}, {}
    for target, members in targets.items():
        active[target] = len(members)
        if with_flags:
            path = members[0].parent / "flagged_obs.dat"
            with path.open("rb") as stream:
                records = list(flag_records(stream))
            matches = set(records) & {p.name for p in members}
            assert len(matches) == len(records) == (1 if target[1] == "m_band" else 2)
            active[target] -= len(matches)
            lists[target] = path, records
    files = [*files, *(path for path, _ in lists.values())]
    duplicate = not targets
    imported = sum(len(paths) for paths in targets.values())
    root, index = tmp / "copy", tmp / "state/index.zip"
    ctx = get_context("spawn")
    pipe, child = ctx.Pipe()
    worker = ctx.Process(target=server, args=(root, index, child, 4000))
    worker.start()
    child.close()
    try:
        port = pipe.recv()
        with TemporaryDirectory(dir=tmp) as profile, browser_session(Path(profile)) as browser:
            browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{port}/")
            browser.click("#add-observations")
            browser.until("return !document.querySelector('#import-picker').disabled", "Cannot start import")
            browser.js(OBSERVE)
            submit(browser, files, drop=duplicate or len(lists) == 1)
            wait_for(lambda: browser.js("return window.measurement.ready"), "No review", timeout=360)
            metrics = browser.js("return window.measurement")
            print("Review", metrics, flush=True)
            assert metrics["counts"] == expected and not metrics["errors"]
            assert metrics["xhr"] == len(files) and metrics["maxActive"] <= 2
            pipe.send("sample")
            disk = pipe.recv()
            checks = "#import-groups input[type=checkbox]"
            if duplicate:
                assert browser.js("return document.querySelector('#import-all').disabled")
                assert not browser.js("return document.querySelectorAll(arguments[0]).length", checks)
                browser.click("#import-cancel")
                browser.until("return !document.querySelector('#archive-import').open", "Cancellation failed")
            else:
                assert browser.js("return document.querySelectorAll(arguments[0]).length", checks) == len(targets)
                assert browser.js("return document.querySelector('#import-groups [data-group]').value") == BAND.parts[0]
                text = browser.js("return document.querySelector('#import-groups').textContent")
                print(text, flush=True)
                assert "Historical flags" in text
                assert browser.js("return document.querySelector('#import-all').disabled")
                for key, band in targets:
                    assert band in text and not (root / BAND.parts[0] / band).exists()
                    selector = f'#import-groups section:has([data-group="{key}"])'
                    assert browser.js("return document.querySelector(arguments[0]).value",
                                      selector + " [data-group]") == BAND.parts[0]
                    browser.click(selector + " input[type=checkbox]")
                for (key, band), (_, records) in lists.items():
                    initial = browser.js("""
                        const section = [...document.querySelectorAll('#import-flags section')]
                            .find(s => s.textContent.includes(arguments[0]));
                        const select = section.querySelector('select');
                        const initial = select.value;
                        if (!initial) {
                            if (!document.querySelector('#import-chosen').disabled) throw Error('Missing assignment');
                            select.value = arguments[1];
                            select.dispatchEvent(new Event('change'));
                        }
                        return initial;
                    """, records[0], key)
                    assert initial == (key if len(lists) == 1 else "")
                browser.click("#import-chosen")
                summary = browser.js("return document.querySelector('#import-flag-summary').textContent")
                print(summary, flush=True)
                for target, (_, records) in lists.items():
                    n = len(records)
                    assert (f"{target[1]} · Records {n} · Matched observations {n} · Unmatched records 0 · "
                            f"Active observations {active[target]}") in summary
                browser.click("#import-commit")
                wait_for(lambda: browser.js("""return window.measurement.committed ||
                    document.querySelector('#import-error').textContent"""), "Import failed", timeout=240)
                metrics = browser.js("return window.measurement")
                assert metrics.get("committed") == imported and not metrics["errors"], metrics
                browser.click("#import-cancel")
                for key, band in targets:
                    browser.until(f"""return !document.querySelector('#archive').inert &&
                        !!document.querySelector('[data-id="{key}"]')""", "Catalogue did not update")
                for (key, band), members in targets.items():
                    if band != "m_band":
                        continue
                    browser.js("""
                        const search = document.querySelector('#archive-search');
                        search.value = 'g107p29';
                        search.dispatchEvent(new Event('input'));
                    """)
                    assert browser.js("return document.querySelector('[name=dataset_id]').value") == key
                    browser.click("#archive-form button")
                    wait_for(lambda: browser.js("return location.hash === '#viewer'"), "Open failed", timeout=180)
                    switch_frame(browser, "viewer")
                    wait_for(lambda: browser.js("""return document.querySelector('#dynamic-spectrum-chart')
                        ?.scientificPlot?.data?.observation_ids.length""") == active[key, band], "No plot", timeout=180)
                    print("Opened", active[key, band], "in RT4SV++ Online", flush=True)
            pipe.send("done")
            result = pipe.recv()
            reads = result.pop("reads")
            assert len(reads) == imported
            assert result["publications"] == int(not duplicate)
            result.update(files_read=len(reads), disk_mib=max(disk, result.pop("zip_peak")) / MIB)
            print(json.dumps(dict(result, browser=metrics)), flush=True)
    finally:
        worker.join(timeout=3)
        if worker.is_alive():
            worker.terminate()
            worker.join()


def compare_reference(tmp, source, index, targets):
    """Independently index the complete original collection on a second disposable tree."""
    with TemporaryDirectory(dir=tmp) as work:
        root = Path(work) / "reference"
        shutil.copytree(source, root / BAND.parts[0], symlinks=True)
        reference = Path(work) / "reference.zip"
        stats = refresh(root, reference)
        assert stats["fits_files"] == 3862 and stats["candidate_files"] == 3650
        assert set(catalogue(reference)) == {key for key, _ in targets}
        with ZipFile(reference) as before, ZipFile(index) as after:
            for key, _ in targets:
                path = f"datasets/{key}.json"
                original, published = (json.loads(z.read(path)) for z in (before, after))
                assert original["flag_file"] == published["flag_file"]
                assert {r["path"]: r["sha256"] for r in original["observations"]} == {
                    r["path"]: r["sha256"] for r in published["observations"]}
        print("Independent reference matched both lists and all eligible FITS digests", flush=True)


def compare_flags(root, index, key, files, original):
    with original.open("rb") as stream:
        records = set(flag_records(stream))
    hashes = {str(Path(BAND.parts[0]) / p.parent.name / p.name): sha256(p.read_bytes()).hexdigest()
              for p in files}
    names = {p.name for p in files}
    excluded = records & names
    with ZipFile(index) as archive:
        entry = json.loads(archive.read(f"datasets/{key}.json"))
        assert entry["flag_file"]["sha256"] == sha256(original.read_bytes()).hexdigest()
        assert {o["path"]: o["sha256"] for o in entry["observations"]} == hashes
    with ZipFile(index.with_name(index.name + ".history")) as archive:
        prior = json.loads(archive.read(f"datasets/{key}.json"))
        old = {o["path"]: o["sha256"] for o in prior["observations"]}
        assert prior["flag_file"]["sha256"] == entry["flag_file"]["sha256"]
        assert old.keys() <= hashes.keys()
        assert excluded <= {Path(name).name for name in old}
        print("Prior generation", len(old), "added", len(hashes) - len(old),
              "changed", [name for name in old if old[name] != hashes[name]], flush=True)
    app = create_app(config=dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True))
    viewer = Session(app, key)
    flags = viewer.flags()
    assert flags["unmatched"] == len(records - names)
    assert len(flags["observations"]) == len(files)
    for field in ("archived", "excluded"):
        assert {o["filename"] for o in flags["observations"] if o[field]} == excluded
    active = viewer.client.get(viewer.url).json["observations"]
    assert {o["filename"] for o in active} == names - excluded
    viewer.edit()
    assert {o["filename"] for o in viewer.client.get(viewer.url).json["observations"]} == names
    print(original.parent.name, len(files), "active", len(active), "excluded", sorted(excluded),
          "unmatched", sorted(records - names), "restored", len(excluded), flush=True)


def benchmark(tmp, source, combined=False, with_flags=False):
    root, index = tmp / "copy", tmp / "state/index.zip"
    assert not (root / BAND.parts[0]).exists()
    assert not any("107p29" in item["object"] for item in catalogue(index).values())
    originals, targets = [], {}
    flags = {p: p.read_bytes() for p in source.glob("*/flagged_obs.dat")}
    for band, label, line, status in (("m_band", "g107p29", "CH3OH 6668", "New source"),
                                       ("x_band", "xc107p29", "CH3OH 12178", "New band")):
        files = []
        for path in sorted((source / band).glob("*.fits")):
            header = fitsio.read_header(str(path), ext=1)
            if header["OBJECT"] == label and header["MOLECULE"] == line:
                files.append(path)
        key = dataset_id(label, line)
        assert files and key not in catalogue(index)
        targets[key, band] = files
        if not combined:
            measure(tmp, files, {(key, band): files}, {status: len(files)}, with_flags)
    if combined:
        files = sorted(source.glob("*_band/*.fits"))
        measure(tmp, files, targets, {"New source": sum(map(len, targets.values())),
                                      "Requires review": 6, "Invalid": 206}, with_flags)
    assert not refresh(root, index)["published"]
    if with_flags:
        compare_reference(tmp, source, index, targets)
    for (key, band), files in targets.items():
        copied = root / BAND.parts[0] / band
        names = {p.name for p in files}
        if with_flags:
            compare_flags(root, index, key, files, source / band / "flagged_obs.dat")
            names.add("flagged_obs.dat")
            assert (copied / "flagged_obs.dat").read_bytes() == flags[source / band / "flagged_obs.dat"]
        assert {p.name for p in copied.iterdir()} == names
        assert all(sha256((copied / p.name).read_bytes()).digest() == sha256(p.read_bytes()).digest()
                   for p in files)
        assert catalogue(index)[key]["observation_count"] == len(files)
        originals.extend(files)
    measure(tmp, originals, {}, {"Duplicate": len(originals)})
    assert all(p.read_bytes() == data for p, data in flags.items())
    print("Imported flags" if with_flags else "Sidecars preserved separately",
          {p.parent.name: sha256(data).hexdigest() for p, data in flags.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--history", required=True, type=Path)
    parser.add_argument("--combined", action="store_true", help="Submit the complete local M and X collection together")
    parser.add_argument("--with-flags", action="store_true", help="Include both original Desktop lists")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        tmp = Path(work).resolve()
        shutil.copytree(args.archive, tmp / "copy", symlinks=True)
        existing = tmp / "copy" / BAND.parts[0]
        if existing.exists():
            existing.rename(tmp / "held-out")
        (tmp / "state").mkdir(mode=0o700)
        shutil.copyfile(args.history, tmp / "state/index.zip.history")
        refresh(tmp / "copy", tmp / "state/index.zip")
        benchmark(tmp, args.source.resolve(), args.combined, args.with_flags)
