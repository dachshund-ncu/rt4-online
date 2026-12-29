"""Execute the unmodified Desktop factory batch first and compare exact stage outputs."""

import argparse
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import pickle
import re
from subprocess import check_output
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep, time
from unittest.mock import patch

from astropy.io import fits
import numpy as np
from ncu_salsa_rt4 import initialize_astronomy, NativeSpectrum, programmatic

from browser_ssddr import setup_astronomy

REVISION = "eba11da99267e1a5e31d624989c48e059bf11385"


def exact(stage, actual, expected):
    a, b = np.asarray(actual), np.asarray(expected)
    assert a.dtype == b.dtype and a.shape == b.shape, (stage, a.dtype, b.dtype, a.shape, b.shape)
    np.testing.assert_array_equal(np.isfinite(a), np.isfinite(b), err_msg=stage)
    assert a.tobytes() == b.tobytes(), (stage, np.flatnonzero(a != b)[:10])


@contextmanager
def observe(model):
    """Record actual tensors, masks and science results without substituting decisions."""
    trace = []
    logits = model.logits

    def inference(self, normalized):
        trace.append(("input", normalized))
        result = logits(self, normalized)
        trace.append(("logits", result))
        return result

    def record(name):
        operation = getattr(programmatic, name)

        def wrapped(*args, **kwargs):
            result = operation(*args, **kwargs)
            if name == "reduce_scan" and result.fit:
                trace.extend([("scan edit", result.edit_mask), ("interpolated", result.interpolated),
                              ("scan support", result.fit.fit.mask), ("scan polynomial", result.fit.fit.baseline),
                              ("scan residual", result.fit.fit.residual), ("contribution", result.contribution.samples)])
            if name == "stack_scans":
                trace.extend([("accepted", result.accepted), ("mean", result.mean)])
            if name == "finish_stack":
                trace.append(("final repair", result.edit_mask))
                if result.baseline_fit:
                    trace.extend([("final support", result.baseline_fit.mask),
                                  ("final polynomial", result.baseline_fit.baseline)])
                trace.append(("final", result.unscaled.samples))
            return result
        return patch.object(programmatic, name, wrapped)

    with ExitStack() as context:
        context.enter_context(patch.object(model, "logits", inference))
        for name in ("reduce_scan", "stack_scans", "finish_stack"):
            context.enter_context(record(name))
        yield trace


def oracle(directory, archive, on_off, limit, endpoint, tables):
    from simpleSingleDishDataReductor.data.automation import DecisionConfig
    from simpleSingleDishDataReductor.data.batch import AutomationOptions, run_batch
    from simpleSingleDishDataReductor.data.calibration_cache import CalibrationCache
    from simpleSingleDishDataReductor.data.programmatic import load_session
    from simpleSingleDishDataReductor.data.workspace import Workspace
    from simpleSingleDishDataReductor.ml.bundles import BundleManager
    from simpleSingleDishDataReductor.ml.segmentation import SegmentationModel

    desktop = Workspace(directory)
    (entry,), _ = desktop.add([archive], on_off=on_off)
    policy = DecisionConfig(max_tsys_k=limit or None, use_calibration_tables=bool(tables),
                            use_nearest_calibration=endpoint)
    manager = BundleManager()
    assert manager.status().factory
    manager.load()

    def loader(path, mode, calibrate, slots):
        session = load_session(path, mode, False, slots)
        if calibrate:
            cache = CalibrationCache(directory=directory / "tables")
            session.replace_calibration_tables(cache.publish_import(cache.prepare_import(tables)))
        return session

    updates = []
    with observe(SegmentationModel) as trace:
        result = run_batch(desktop, AutomationOptions(policy=policy), loader=loader,
                           cancelled=Event(), report=updates.append)
    assert result.completed == 1, updates[-1].message
    return entry, trace


def compare_fits(actual, expected):
    with fits.open(actual) as left, fits.open(expected) as right:
        exact("FITS circular payload", left[1].data.view(np.uint8), right[1].data.view(np.uint8))
    # Compare every byte, including padding. Only the producer and calibration
    # generation IDs may differ, with the same table contents and checksum.
    raw, reference = actual.read_bytes(), expected.read_bytes()
    assert len(raw) == len(reference)
    changes = []
    for offset in range(0, len(raw), 80):
        a, b = raw[offset:offset + 80], reference[offset:offset + 80]
        if a != b:
            assert a[:8] == b[:8] and a[:8].strip() in (b"VERSION", b"CALGEN1", b"CALGEN2"), (a, b)
            changes.append(a[:8].decode().strip())
    a, b = map(NativeSpectrum.from_fits, [actual, expected])
    for key in ("LHC", "RHC", "I", "V"):
        exact("readback " + key, a.samples(key), b.samples(key))
    exact("velocity", a.velocity, b.velocity)
    assert a.metadata.iso_time == b.metadata.iso_time and a.metadata.mjd == b.metadata.mjd
    print("FITS", a.metadata.iso_time, "different cards", changes)


def live_client(root, astronomy, left, right):
    from rt4_online.ssddr import create_app
    from rt4_online.ssddr.calibration_tables import CachedPair, CalibrationCache, TableFiles

    cache = root / "cache"
    CalibrationCache(cache)._publish(CachedPair(time(), TableFiles("CALTAB_M", left, right)))
    app = create_app(astronomy_dir=astronomy, config={
        "TESTING": True, "SSDDR_WORKSPACE_DIR": root / "server", "SSDDR_CALIBRATION_REFRESH": False,
        "SSDDR_CALIBRATION_CACHE_DIR": cache,
    })
    client = app.test_client()
    client.environ_base["HTTP_X_CSRF_TOKEN"] = re.search('data-csrf="([0-9a-f]+)"', client.get("/").text)[1]
    return client


def verify_published(client, archive, mode, limit, endpoint, direct, use_tables):
    with archive.open("rb") as stream:
        item = client.post("/review", data=dict(archive=(stream, archive.name), mode=mode,
                           table_calibration="on" if use_tables else "off")).json["entry"]
    settings = dict(calibration="endpoint" if endpoint else "inherit", max_tsys_k=limit)
    response = client.post("/review/automation", json=dict(id=item["id"], entries=[item], settings=settings))
    assert response.status_code == 202, response.json
    deadline = monotonic() + 30
    while monotonic() < deadline:
        status = client.get("/review/automation").json["batch"]
        if status["done"]:
            break
        sleep(.05)
    assert status["completed"] == 1, status
    current = status["updates"][0]["entry"]
    assert current["completed"] and current["export_current"]
    export = client.post(f"/review/{item['id']}/export", json=dict(revision=current["revision"]))
    assert client.get(export.json["download"]).data == direct.read_bytes(), "worker publication differs from direct output"


def compare(directory, archive, on_off=False, limit=0, endpoint=False, client=None, *, calibrate=True, calibration_pair=None):
    from rt4_online.ssddr import automation, review, segmentation, workspace
    from rt4_online.ssddr.calibration_tables import TableFiles

    directory.mkdir()
    tables = None
    if not on_off and calibrate:
        tables = directory / "CALTAB_M"
        tables.mkdir()
        left, right = (b"7000 2\n7200 4\n", b"7000 3\n7200 5\n") if endpoint else (
            b"7500 2\n7600 4\n", b"7500 3\n7600 5\n")
        if calibration_pair is not None:
            left, right = calibration_pair
        (tables / "CALTAB_L1").write_bytes(left)
        (tables / "CALTAB_R1").write_bytes(right)
    print(archive.name, "max Tsys", limit, "endpoint", endpoint, sha256(archive.read_bytes()).hexdigest())
    entry, expected = oracle(directory, archive, on_off, limit, endpoint, tables)
    snapshot = directory / "review"
    review.prepare_review(archive, snapshot, on_off=on_off)
    prepared = pickle.loads((snapshot / "prepared.pickle").read_bytes())
    state = workspace.Workspace.create(json.loads((snapshot / "metadata.json").read_bytes()), (3, 4))
    state.automatic_calibration = bool(tables)
    if tables:
        state.tables["CALTAB_M"] = TableFiles("CALTAB_M", left, right)
    settings = automation.Settings(max_tsys_k=limit, calibration="endpoint" if endpoint else "inherit")
    segmentation.load_factory()
    with observe(segmentation.SegmentationModel) as trace:
        product, _ = automation.reduce_automatic(prepared, state, settings, lambda: None, lambda _: None)
    stages = []
    for i, ((key, actual), (original, reference)) in enumerate(zip(trace, expected, strict=True)):
        assert key == original, (i, key, original)
        exact((i, key), actual, reference)
        values = np.asarray(actual)
        stages.append([key, str(values.dtype), values.shape, sha256(values.tobytes()).hexdigest()])
    (directory / "stages.json").write_text(json.dumps(stages))
    assert sum(key == "input" for key, _ in trace) == (2 if on_off else 4)
    for name in workspace.POLARIZATIONS:
        desktop = entry.session.polarization_reviews[name]
        row = state.pol(name)
        assert tuple(row.order) == desktop.accepted
        assert row.factor == entry.session.saved_calibration[name][0]
        print(name, "accepted", row.order, "factor", row.factor)
        for i, original in [*desktop.scan_proposals.items(), (None, desktop.final_proposal)]:
            if i is None:
                saved = row.proposals["final"]
            else:
                saved = row.proposals["scans"][i]
                assert original.accepted == saved["proposed"] == (row.decisions[i].status == "accepted")
            if original.labels is None:
                assert "labels" not in saved
                continue
            reconstructed = np.full(len(original.labels), -1)
            for label, runs in saved["labels"].items():
                for a, b in runs:
                    reconstructed[a - 1:b] = segmentation.CLASS_IDS[label]
            exact((name, i, "labels"), reconstructed, original.labels)
            rfi = tuple((a - 1, b - 1) for a, b in saved["rfi"]) if i is None else saved["rfi"]
            assert rfi == original.rfi
            if original.baseline:
                assert saved["order"] == original.baseline.order and settings.edge_fraction == original.baseline.edge_fraction
                bounds = tuple((a - 1, b) for a, b in saved["continuum"]) if i is None else saved["continuum"]
                assert bounds == original.baseline.bounds
    replay = review.combined_product(prepared, state, {p: review.PolarizationCache() for p in workspace.POLARIZATIONS})
    for source in (product, replay):
        for label, actual, reference in zip(("I", "V", "LHC", "RHC"), (
                source.stokes.i, source.stokes.v, source.lhc.spectrum.samples, source.rhc.spectrum.samples),
                entry.session.getFinalPols(), strict=True):
            exact("working " + label, actual, reference)
    dest = directory / "online.fits"
    review.write_product(product, dest, f"Online {version('rt4-online')}")
    compare_fits(dest, entry.fits_path)
    if client is None:
        if not tables:
            raise ValueError("Provide the batch client when running without calibration tables")
        client = live_client(directory, directory.parent / "astronomy", left, right)
    verify_published(client, archive, "on-off" if on_off else "frequency-switch", limit, endpoint, dest, bool(tables))
    print(len(trace), "stage arrays identical and worker FITS exact")
    return client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path, default=Path("../simpleSingleDishDataReductor"))
    parser.add_argument("--salsa", type=Path, default=Path("../ncu-salsa-rt4"))
    parser.add_argument("--desktop-revision", default=REVISION, help="exact coordinated Desktop commit")
    parser.add_argument("--desktop-site", type=Path, help="append Desktop site-packages for its Python helpers")
    parser.add_argument("--de430", type=Path, required=True)
    args = parser.parse_args()
    desktop = args.desktop.resolve()
    assert check_output(["git", "rev-parse", "HEAD"], cwd=desktop).decode().strip() == args.desktop_revision
    assert not check_output(["git", "diff", "HEAD", "--", "src", "pyproject.toml"], cwd=desktop)
    sys.dont_write_bytecode = True
    if args.desktop_site:
        sys.path.append(str(args.desktop_site.resolve()))
    sys.path.insert(0, str(desktop / "src"))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for key in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            (root / key).mkdir()
            os.environ[key] = str(root / key)
        a = root / "astronomy"
        setup_astronomy(a, args.salsa.resolve(), args.de430.resolve(),
                        json.loads((args.salsa / "tests/reference/ssddr/manifest.json").read_bytes()))
        initialize_astronomy(iers_a=a / "finals2000A.all", iers_b=a / "eopc04.1962-now",
                             ut1_iers_b=a / "bundled-eopc04.1962-now", leap_seconds=a / "Leap_Second.dat",
                             de430=a / "de430.bsp")
        fs = desktop / "tests/sample_data/g30p398_20160517.tar.bz2"
        client = compare(root / "fs", fs)
        water = desktop / "tests/sample_data_k/g111p25_20170318.tar.bz2"
        compare(root / "G111-FS", water, client=client, calibrate=False)
        compare(root / "forced-on-off-stress", water, on_off=True, client=client)
        compare(root / "endpoint", fs, limit=26, endpoint=True)


if __name__ == "__main__":
    main()
