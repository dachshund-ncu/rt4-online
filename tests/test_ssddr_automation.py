"""Factory contract, scheduler isolation and late candidate publication."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import pickle
from queue import Queue
from shutil import copytree
from threading import Event
from time import monotonic, sleep

import numpy as np
import pytest

from rt4_online import ssddr
from rt4_online.ssddr import automation, review_routes, segmentation
from rt4_online.ssddr.batch import Batch
from rt4_online.ssddr.calibration_tables import TableFiles
from rt4_online.ssddr.workspace import ReviewError, Workspace, apply_table, transition
from test_ssddr_online import META, add, call, checked, export_url, online, open_online, prepare


URL = "/review/automation"


def test_factory_pair_and_manifest():
    manifest = json.loads((segmentation.FACTORY / "manifest.json").read_bytes())
    models, identity = segmentation.load_factory()
    assert segmentation.load_factory()[0] is models
    assert identity["version"] == manifest["model_version"] == "0.1.0"
    for stage, model in models.items():
        spec = manifest["models"][stage]
        raw = (segmentation.FACTORY / spec["file"]).read_bytes()
        assert len(raw) > 50000 and not raw.startswith(b"version https://git-lfs")
        assert identity[stage] == spec["sha256"] == sha256(raw).hexdigest()
        assert model.session.get_providers() == ["CPUExecutionProvider"]
        assert model.class_ids == ((0, 2, 1, 3) if stage == "scan" else (0, 2, 1))
        count = []
        output = model.predict(np.ones((3, 2048)), batch_size=2, checkpoint=lambda: count.append(1))
        assert len(count) == 2 and output.shape == (3, 2048, len(model.class_ids))


@pytest.mark.parametrize("filename", ["manifest.json", "scan_annotator.onnx", "final_scan_annotator.onnx"])
def test_missing_or_invalid_factory_has_actionable_error(tmp_path, monkeypatch, filename):
    target = tmp_path / "factory"
    copytree(segmentation.FACTORY, target)
    monkeypatch.setattr(segmentation, "FACTORY", target)
    segmentation.load_factory.cache_clear()
    path = target / filename
    path.write_bytes(b"version https://git-lfs.github.com/spec/v1")
    with pytest.raises(ReviewError, match="Reinstall.*checksum"):
        segmentation.load_factory()
    path.unlink()
    with pytest.raises(ReviewError, match="Reinstall"):
        segmentation.load_factory()


def test_v1_inputs_quality_and_bracketed_emission():
    values = np.tile([0., 1., 2., 3.], 512)
    normalized = segmentation.preprocess(values)
    assert normalized.flags.c_contiguous and normalized.dtype == np.float32
    np.testing.assert_array_equal(normalized[0, 0], ((values - 1.5) / 1.5).astype("f4"))
    values.fill(1.)
    values[0:2] = [-90, 90]
    np.testing.assert_array_equal(segmentation.preprocess(values)[0, 0, :3], [-64, 64, 0])
    settings = automation.Settings()
    for tsys in (0., np.inf, -1., 1000.):
        assert settings._quality_reason(values, np.array([tsys, 25.]))
    assert settings._quality_reason(np.ones(4), np.ones(2))
    values[-1] = np.nan
    assert settings._quality_reason(values, np.ones(2))
    with pytest.raises(ValueError):
        segmentation.preprocess(values)
    labels = np.zeros(32, dtype=np.uint8)
    labels[3:5] = 1
    labels[[11, 15, 20]] = 2
    proposal = automation.proposal(labels, settings, final=True)
    assert proposal["labels"]["continuum"] == ((1, 3), (6, 11), (13, 15), (17, 20), (22, 32))
    assert proposal["continuum"] == ((1, 3), (6, 11), (17, 20), (22, 32))
    assert proposal["rfi"] == ((4, 5),)
    assert not automation.proposal(np.ones(32), settings)["proposed"]


def test_endpoint_is_only_automatic_with_explicit_permission():
    workspace = Workspace.create(META, (1, 2))
    workspace.tables["CALTAB_M"] = TableFiles("CALTAB_M", b"7000 1\n7200 2\n", b"7000 3\n7200 4\n")
    row = workspace.pol("LHC")
    with pytest.raises(ValueError):
        apply_table(workspace, row, "LHC", required=True, use_nearest=False)
    assert row.factor is None
    apply_table(workspace, row, "LHC", required=True, use_nearest=True)
    assert row.factor == 2 and row.calibration_warning["endpoint_mjd"] == 57200
    transition(workspace, dict(action="automatic_calibration", enabled=False))
    assert row.factor is None and not row.calibration_warning


def test_replacement_retains_saved_factors_only_when_requested():
    original = Workspace.create(META, (2, 3))
    original.polarizations["LHC"].set_calibration(1.75)
    original.polarizations["RHC"].set_calibration(2.5)
    for policy in ("inherit", "none", "retain"):
        batch = Batch("owner", "id", [], 0, automation.Settings(calibration=policy), (1, 2), {})
        candidate = batch.workspace(META, original, True)
        assert candidate.selected_bbcs == (2, 3)
        assert candidate.automatic_calibration == (policy != "none")
        for pol, row in candidate.polarizations.items():
            saved = original.polarizations[pol]
            assert row is not saved
            if policy == "retain":
                decision = automation.calibrate(candidate, row, pol, None, policy)
                assert decision.method == "MANUAL" and decision.factor == saved.factor
                row.set_calibration(None)
                with pytest.raises(ReviewError, match="no saved coefficient"):
                    automation.calibrate(candidate, row, pol, None, policy)
            else:
                assert row.factor is None
            assert saved.factor == (1.75 if pol == "LHC" else 2.5)


@pytest.fixture
def controlled(monkeypatch, tmp_path):
    """Hold a serialized candidate until the test releases publication."""
    gate = Event()
    starts = Queue()
    monkeypatch.setattr(review_routes, "validate_archive", lambda _: None)

    def run(self, directory):
        if (directory / "prepare.json").exists():
            path = directory / "review"
            path.mkdir()
            tuning = json.loads((directory / "tuning.json").read_bytes())
            (path / "metadata.json").write_text(json.dumps(dict(META, rest=dict(META["rest"], policy=tuning["rest_policy"]))))
            return 0
        workspace, settings = pickle.loads((directory / "auto.pickle").read_bytes())
        workspace.rhc_unlocked = True
        workspace.stage = "Export"
        for row in workspace.polarizations.values():
            row.summary = row.confirmed = True
        (directory / "candidate.pickle").write_bytes(pickle.dumps((workspace, {})))
        (directory / "result.fits").write_bytes(workspace.metadata["filename"].encode())
        starts.put((directory, workspace))
        assert gate.wait(5)
        if settings.max_tsys_k == 1:
            (directory / "error.txt").write_text("No scans accepted")
            return 2
        return 0

    monkeypatch.setattr(ssddr.ViewWorker, "run", run)
    app = ssddr.create_app(config={"TESTING": True, "SSDDR_CALIBRATION_REFRESH": False,
        "SSDDR_WORKSPACE_DIR": tmp_path, "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "tables",
        "SSDDR_QUEUE_CAPACITY": 2, "SSDDR_BBC_DEFAULTS": (1, 2)})
    yield app, starts, gate
    gate.set()


def submit(client, headers, items, key="batch", **options):
    return client.post(URL, headers=headers, json=dict(id=key, entries=[
        dict(id=item["id"], revision=item["revision"]) for item in items], **options))


def completed(client, headers):
    deadline = monotonic() + 6
    while monotonic() < deadline:
        status = checked(client.get(URL, headers=headers), "batch")
        if status["done"]:
            return status
        sleep(.01)
    pytest.fail("Batch did not finish")


def test_stable_membership_round_robin_and_ownership(controlled):
    app, starts, gate = controlled
    owner, headers = open_online(app)
    other, token = open_online(app)
    items = [add(owner, headers).json["entry"] for _ in range(5)]
    assert submit(owner, {}, items).status_code == 403
    assert submit(other, token, items).status_code == 422
    assert submit(owner, headers, items).status_code == 202
    directory, first = starts.get(timeout=3)
    assert first.selected_bbcs == (1, 2)
    assert submit(owner, headers, items).status_code == 200
    assert submit(owner, headers, items, "different").status_code == 409
    assert other.get(URL, headers=token).json["batch"] is None
    assert other.delete(URL, headers=token, json={"id": "batch"}).status_code == 409
    late = add(owner, headers).json["entry"]
    neighbor = add(other, token).json["entry"]
    assert submit(other, token, [neighbor], bbcs=[2, 3]).status_code == 202
    gate.set()
    assert starts.get(timeout=3)[1].selected_bbcs == (2, 3)
    assert completed(other, token)["completed"] == 1
    result = completed(owner, headers)
    assert result["total"] == result["completed"] == 5
    assert not directory.exists()
    assert not owner.get(f"/review/{late['id']}/open", headers=headers).json["entry"]["prepared"]
    assert submit(owner, headers, items).json["batch"]["done"]
    assert submit(owner, headers, items, "stale").status_code == 422
    assert owner.get(URL + "?id=batch&since=5", headers=headers).json["batch"]["updates"] == []


@pytest.mark.parametrize("action", ["reset", "remove", "cancel", "preference"])
def test_late_automatic_worker_cannot_resurrect_or_publish(controlled, action):
    app, starts, gate = controlled
    client, headers = open_online(app)
    item, peer = [add(client, headers).json["entry"] for _ in range(2)]
    assert submit(client, headers, [item, peer]).status_code == 202
    directory, _ = starts.get(timeout=3)
    if action == "remove":
        assert client.delete("/review/" + item["id"], headers=headers, json={"revision": 0}).status_code == 200
    elif action == "cancel":
        assert client.delete(URL, headers=headers, json={"id": "batch"}).status_code == 200
    elif action == "preference":
        assert call(client, headers, item, action="automatic_calibration", enabled=True).status_code == 200
    else:
        assert call(client, headers, item, "reset").status_code == 200
    assert (directory / "cancel").exists()
    gate.set()
    result = completed(client, headers)
    assert result["cancelled"] == (2 if action == "cancel" else 1)
    assert not result["failed"] and not directory.exists()
    assert client.get("/review/fits.zip", headers=headers).json["ready"] == (
        [] if action == "cancel" else [dict(id=peer["id"], revision=1)])


def test_failed_and_cancelled_replacements_leave_original_current(controlled):
    app, starts, gate = controlled
    client, headers = open_online(app)
    item = add(client, headers).json["entry"]
    gate.set()
    assert submit(client, headers, [item]).status_code == 202
    entry = completed(client, headers)["updates"][0]["entry"]
    starts.get(timeout=3)
    link = export_url(client, headers, entry)
    assert submit(client, headers, [entry], "implicit").status_code == 422
    assert submit(client, headers, [entry], "fail", replace=True, settings=dict(max_tsys_k=1)).status_code == 202
    assert completed(client, headers)["failed"] == 1
    assert client.get(link).status_code == 200
    starts.get(timeout=3)
    gate.clear()
    assert submit(client, headers, [entry], "stop", replace=True).status_code == 202
    starts.get(timeout=3)
    assert client.delete(URL, headers=headers, json={"id": "stop"}).status_code == 200
    gate.set()
    assert completed(client, headers)["cancelled"] == 1
    assert client.get(link).status_code == 200
    assert submit(client, headers, [entry], "retry", replace=True).status_code == 202
    assert completed(client, headers)["completed"] == 1
    assert client.get(link).status_code == 404
    assert len(list(Path(app.extensions["ssddr_storage"].name).glob("*/result.fits"))) == 1


def test_settings_and_grid_guard():
    with pytest.raises(ReviewError):
        automation.Settings(edge_fraction=.5)
    with pytest.raises(ReviewError):
        automation.Settings(repair_rfi="true")
    with pytest.raises(ReviewError):
        automation.Settings(batch_size=True)
    state = Workspace.create(dict(META, compatible=[]), (1, 2))
    state.polarizations["RHC"].bbc = 2
    with pytest.raises(ReviewError, match="permission"):
        automation.reduce_automatic(None, state, automation.Settings(), lambda: None, lambda _: None)


def test_scan_and_final_support_fallback_retain_original_proposals(monkeypatch):
    from types import SimpleNamespace
    from ncu_salsa_rt4 import programmatic

    scan = SimpleNamespace(sourcename="test", isotime="2023-02-25T00:00:00", mjd=60000., NNch=128,
                           rest=[6668.] * 4, bw=[4.] * 4, vlsr=[0.] * 4, tsys=[21000.] * 4,
                           AZ=0., EL=42., rah=1, ram=2, ras=3, decd=4, decm=5, decs=6)
    pairs = [SimpleNamespace(mjd=60000., pols=np.cos(np.arange(512.).reshape(4, 128) + i)) for i in range(2)]
    prepared = programmatic.prepare_observation(SimpleNamespace(scans=[scan] * 4, mergedScans=pairs,
                                                               mjd=60000., isOnOff=False))
    state = Workspace.create(dict(META, channels=128), (1, 2))
    state.automatic_calibration = False
    settings = automation.Settings(scan_order=1, final_order=1, min_continuum_span=0., min_continuum_fraction=0.)

    def labels(model, samples, *_):
        # The first scan and final have sufficient predicted continuum only
        # before edge exclusion. The second scan retains usable fit support.
        values = np.zeros(samples.shape, dtype=np.uint8)
        values[0, 1:-1] = 2
        values[0, 5] = 1
        return values

    monkeypatch.setattr(automation, "_infer", labels)
    product, _ = automation.reduce_automatic(prepared, state, settings, lambda: None, lambda _: None)
    for pol, spectrum in (("LHC", product.lhc), ("RHC", product.rhc)):
        row = state.pol(pol)
        assert row.order == [1] and row.decisions[0].status == "rejected"
        assert not row.decisions[0].edits and not row.final
        for proposal in (row.proposals["scans"][0], row.proposals["final"]):
            assert proposal["proposed"] and proposal["rfi"] == ((6, 6),)
            assert "edge exclusion" in proposal["fallback"]
        samples = programmatic.reduce_scan(prepared, row.bbc, programmatic.ScanDecision(
            1, programmatic.ScanBaseline(1, ((1, 128),), .01))).contribution.samples
        assert spectrum.spectrum.samples.tobytes() == samples.tobytes()


def test_batch_protects_idle_owner_and_then_expires(controlled, monkeypatch, tmp_path):
    app, starts, gate = controlled
    from rt4_online.ssddr import workspace_storage

    clock = [0.]
    monkeypatch.setattr(workspace_storage, "monotonic", lambda: clock[0])
    client, headers = open_online(app)
    item = add(client, headers).json["entry"]
    submit(client, headers, [item])
    starts.get(timeout=3)
    clock[0] += 7200
    assert client.get(URL, headers=headers).json["batch"]["current"]
    gate.set()
    assert completed(client, headers)["completed"] == 1
    clock[0] += 7200
    assert client.get(URL, headers=headers).json["batch"] is None
    assert not list(tmp_path.rglob("result.fits"))


def test_batch_keeps_prepared_policy_and_captures_new_policy(controlled):
    app, starts, gate = controlled
    client, headers = open_online(app)
    first, second = [add(client, headers).json["entry"] for _ in range(2)]
    assert submit(client, headers, [first], rest_policy="bogus").status_code == 422
    gate.set()
    assert submit(client, headers, [first], rest_policy="native").status_code == 202
    current = completed(client, headers)["updates"][0]["entry"]
    assert current["rest"]["policy"] == "native"
    assert submit(client, headers, [current, second], key="replace", replace=True,
                  rest_policy="legacy_exact").status_code == 202
    updates = completed(client, headers)["updates"]
    assert [u["entry"]["rest"]["policy"] for u in updates] == ["native", "legacy_exact"]


def test_model_regions_remain_explicit_and_distinct():
    settings = automation.Settings()
    labels = np.zeros(4096, dtype=np.uint8)
    assert automation.proposal(labels, settings)["continuum"] == ((1, 4096),)
    labels[:100] = 2
    assert automation.proposal(labels, settings, final=True)["continuum"] == ((101, 4096),)
    labels[100:3900] = 1
    assert not automation.proposal(labels, settings)["proposed"]
    labels[:] = 2
    assert "continuum" in automation.proposal(labels, settings, final=True)["reason"]


def test_tsys_manual_bulk_reset_and_workspace_isolation():
    def reading(i, k, line="ch3oh_6668", substituted=False):
        return dict(scan_index=i, bbc_slot=3, measured_k=str(k), transition_id=line, substituted=substituted)

    metadata = dict(bbcs=[dict(slot=3, rest_mhz=6668), dict(slot=4, rest_mhz=6668)],
                    channels=2048, observing_mode="frequency-switch", compatible=[[3, 4]],
                    pairs=[dict(id=k) for k in "abcde"],
                    diagnostics=dict(amplitude=[[], [], [1] * 5, []]),
                    tsys_readings={"3": [[reading(0, 70), reading(1, 71)],
                                         [reading(2, 70), reading(3, 300, "exoh_6035")],
                                         [reading(4, -1, substituted=True), reading(5, 23)],
                                         [reading(6, "inf"), reading(7, 0)],
                                         [reading(8, 24), reading(9, "nan")]]})
    state = Workspace.create(metadata, (3, 4))
    other = Workspace.create(metadata, (3, 4))

    def apply(action, **fields):
        transition(state, dict(action=action, pol="LHC", **fields))

    row = state.pol("LHC")
    with pytest.raises(ReviewError, match="Scan 2, BBC slot 3, Tsys 71 K, limit 70 K"):
        apply("accept", pair="a")
    apply("threshold_scan", pair="b", threshold=2)
    assert row.order == [1]
    apply("tsys_limit", max_tsys_k=300)
    apply("accept", pair="a")
    assert row.order == [1, 0]
    assert "manual" in state.payload()["polarizations"]["LHC"]["tsys"]["a"]["summary"]
    assert other.pol("LHC").max_tsys_k == 0 and not other.pol("LHC").order
    assert state.polarizations["RHC"].max_tsys_k == 0
    for pair, reason in zip("cde", ("substituted", "nonpositive", "nonfinite"), strict=True):
        with pytest.raises(ReviewError, match=reason):
            apply("accept", pair=pair)
    row.summary = row.confirmed = True
    apply("tsys_limit", max_tsys_k=0)
    assert row.order == [1] and not row.summary and not row.confirmed
    apply("tsys_limit", max_tsys_k=1)
    assert not row.order and state.export_block
    with pytest.raises(ReviewError, match="Accept at least"):
        apply("summary")
    for value in (True, -1, None, np.nan, np.inf, "70"):
        with pytest.raises(ReviewError):
            apply("tsys_limit", max_tsys_k=value)


def test_tsys_g23_real_factory_and_export(tmp_path):
    import subprocess
    import sys
    from astropy.utils import data, iers

    archive = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives/g23p207_20180120.tar.bz2"
    kernel = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de430.bsp"
    if not archive.exists() or not all(data.is_url_in_cache(key) for key in (kernel, iers.IERS_B_URL)):
        pytest.skip("Offline integration requires G23.207, IERS B and DE430")
    # Keep barycorrpy and the worker's astronomy state out of the web process.
    subprocess.run([sys.executable, "-c",
                    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
                    "from test_ssddr_automation import _check_raw_tsys; _check_raw_tsys()",
                    str(Path(__file__).resolve().parent), str(archive), str(tmp_path)], cwd=tmp_path, check=True)


def _check_raw_tsys():
    import sys
    from astropy.utils import data, iers
    from ncu_salsa_rt4 import FitsSpectrum
    from rt4_online.ssddr import review

    archive, tmp_path = map(Path, sys.argv[1:])
    folder = tmp_path / "review"
    with data.conf.set_temp("allow_internet", False), iers.conf.set_temp("auto_download", False):
        review.prepare_review(archive, folder, on_off=False)
    metadata = json.loads((folder / "metadata.json").read_text())
    models, _ = segmentation.load_factory()
    calls = []
    logits = segmentation.SegmentationModel.logits

    def trace(model, spectra):
        calls.append(len(spectra))
        return logits(model, spectra)

    type(models["scan"]).logits = trace
    state = Workspace.create(metadata, (3, 4))
    state.automatic_calibration = False
    with pytest.raises(ReviewError, match="slot 3"):
        transition(state, dict(action="accept", pol="LHC", pair=metadata["pairs"][0]["id"]))

    def batch():
        with (tmp_path / "auto.pickle").open("wb") as stream:
            pickle.dump((state, automation.Settings(calibration="none", allow_mismatch=True)), stream)
        automation.run_candidate(tmp_path, "test")

    output = tmp_path / "result.fits"
    with pytest.raises(ReviewError, match="No scans accepted"):
        batch()
    assert not calls and not output.exists() and not (tmp_path / "candidate.pickle").exists()
    for pol, slot in (("LHC", 1), ("RHC", 4)):
        transition(state, dict(action="bbc", pol=pol, slot=slot))
    batch()
    assert calls == [15, 1, 15, 1]
    assert np.isfinite(FitsSpectrum(str(output)).i_tab).all()
    with data.conf.set_temp("allow_internet", False), iers.conf.set_temp("auto_download", False):
        _check_hard_rejections(archive, tmp_path / "faults", models["scan"], calls)


def _check_hard_rejections(archive, folder, model, calls):
    from unittest.mock import patch

    from ncu_salsa_rt4.scan import Scan
    from rt4_online.ssddr import review
    from rt4_online.ssddr.workspace import Polarization

    # Change only the worker's in-memory slot 1 values before the reader's fallback.
    invalid = (-7., np.nan, 0., np.inf, -np.inf)
    faults = {4 * i + member * 3: value for i, value in enumerate(invalid) for member in (0, 1)}
    scale = Scan.scale_tsys_to_mK

    def inject(scan):
        if scan.scan_index in faults:
            scan.tsys[0] = faults[scan.scan_index]
        if scan.scan_index in (20, 21):
            scan.tsys[0] = 1000.  # Positive control at the historical fallback value.
        scale(scan)

    with patch.object(Scan, "scale_tsys_to_mK", inject):
        review.prepare_review(archive, folder, on_off=False)
    metadata = json.loads((folder / "metadata.json").read_text())
    with (folder / "prepared.pickle").open("rb") as stream:
        prepared = pickle.load(stream)
    state = Workspace.create(metadata, (1, 4))
    transition(state, dict(action="tsys_limit", pol="LHC", max_tsys_k=2000))
    left = state.pol("LHC")
    status = state.payload()["polarizations"]["LHC"]["tsys"]

    settings = automation.Settings(max_tsys_k=2000)
    auto = Polarization(1)
    calls.clear()
    automation.reduce_scans(prepared, auto, "LHC", model, settings, lambda: None, dict(scan=0.))
    assert calls == [5]
    for index, (member, value) in enumerate(faults.items()):
        key = metadata["pairs"][index]["id"]
        check = state.tsys_checks(left, index)[member % 2]
        assert check.reading.scan_index == member and check.hard_reason
        np.testing.assert_equal(check.reading.measured_k, value)
        assert check.reading.substituted == (value < 0)
        assert status[key]["hard_rejected"] and check.summary in status[key]["reason"]
        proposal = auto.proposals["scans"][index]
        assert check.summary in proposal["reason"] and "labels" not in proposal
        with pytest.raises(ReviewError, match="hard rejection"):
            transition(state, dict(action="accept", pol="LHC", pair=key))
    assert "labels" in auto.proposals["scans"][10]
    transition(state, dict(action="threshold_scan", pol="LHC", pair=metadata["pairs"][0]["id"], threshold=1e99))
    assert left.order == list(range(10, 15))
    transition(state, dict(action="tsys_limit", pol="LHC", max_tsys_k=0))
    assert left.order == list(range(11, 15))
    good = Polarization(2)
    automation.reduce_scans(prepared, good, "LHC", model, settings, lambda: None, dict(scan=0.))
    assert calls == [5, 15] and good.order == list(range(15))


def test_x_automatic_batch_ignores_old_tables_and_rejects_retained_table_factors():
    meta = dict(META, bbcs=[dict(info, rest_mhz=12178.595) for info in META["bbcs"]])
    x = TableFiles("CALTAB_X", b"8118 2\n", b"8118 3\n")
    m = TableFiles("CALTAB_M", b"8118 2\n8120 4\n", b"8118 5\n8120 7\n")
    previous = Workspace.create(meta, (1, 2))
    previous.tables[x.band] = x
    previous.pol("LHC").set_calibration(2, x)
    batch = Batch("owner", "id", [], 0, automation.Settings(calibration="inherit"), (1, 2), {m.band: m, x.band: x})
    for metadata, old, expected in ((META, None, 3), (meta, previous, None), (META, None, 3)):
        candidate = batch.workspace(metadata, old, True)
        row = candidate.pol("LHC")
        result = automation.calibrate(candidate, row, "LHC", None, "inherit")
        assert result.factor == expected and row.factor == expected
        assert x.band not in candidate.tables
    for policy in ("table", "endpoint"):
        with pytest.raises(ReviewError, match="CALTAB_X"):
            automation.calibrate(previous, previous.pol("LHC"), "LHC", None, policy)
    retain = Batch("owner", "id", [], 0, automation.Settings(calibration="retain"), (1, 2), {})
    with pytest.raises(ReviewError, match="CALTAB_X"):
        retain.workspace(meta, previous, True)
    previous.pol("LHC").set_calibration(2.5)
    candidate = retain.workspace(meta, previous, True)
    assert automation.calibrate(candidate, candidate.pol("LHC"), "LHC", None, "retain").factor == 2.5


@pytest.mark.parametrize("rest_mhz", [12178.595, 22235., 1665.])
def test_unsupported_fits_batch_then_manual_review(tmp_path, monkeypatch, rest_mhz):
    from types import SimpleNamespace
    from astropy.io import fits
    from ncu_salsa_rt4 import programmatic
    from ncu_salsa_rt4.transitions import load_transition_registry
    from rt4_online.ssddr import review

    scan = SimpleNamespace(sourcename="syntheticX", isotime="2023-02-25T00:00:00", mjd=60000., NNch=128,
                           rest=[rest_mhz] * 4, bw=[4.] * 4, vlsr=[0.] * 4, tsys=[21000.] * 4,
                           AZ=0., EL=42., rah=1, ram=2, ras=3, decd=4, decm=5, decs=6)
    pairs = [SimpleNamespace(mjd=60000., pols=np.cos(np.arange(512.).reshape(4, 128) + i)) for i in range(2)]
    prepared = programmatic.prepare_observation(SimpleNamespace(scans=[scan] * 4, mergedScans=pairs,
                                                               mjd=60000., isOnOff=False),
                                               registry=load_transition_registry())
    metadata = dict(META, mjd=60000., channels=128, observing_mode="frequency-switch",
                    bbcs=[dict(info, rest_mhz=rest_mhz) for info in META["bbcs"]])
    settings = automation.Settings(scan_order=1, final_order=1)
    batch = Batch("owner", "id", [], 0, settings, (1, 2), {})
    state = batch.workspace(metadata, None, True)
    monkeypatch.setattr(automation, "_infer", lambda model, samples, *_: np.zeros(samples.shape, dtype=np.uint8))
    auto, _ = automation.reduce_automatic(prepared, state, settings, lambda: None, lambda _: None)
    automatic = tmp_path / "automatic.fits"
    automation.write_product(auto, automatic, "test")
    cache = {pol: review.PolarizationCache() for pol in ("LHC", "RHC")}

    def export(name):
        folder = tmp_path / name
        folder.mkdir()
        review.worker_output(folder, prepared, state, cache, "export", "LHC", None, "test")
        return folder / "reduced.fits"

    kelvin = export("reopened")
    for pol, factor in (("LHC", 2.), ("RHC", 3.)):
        transition(state, dict(action="calibrate", pol=pol, factor=factor))
        transition(state, dict(action="confirm", pol=pol))
    jy = export("manual")
    with fits.open(automatic) as first, fits.open(kelvin) as raw, fits.open(jy) as scaled:
        for i, factor in enumerate((2., 3.), start=1):
            column = f"Pol {i}"
            assert first[1].header[f"TUNIT{i}"] == raw[1].header[f"TUNIT{i}"] == "K"
            assert first[1].header[f"CALMETH{i}"] == raw[1].header[f"CALMETH{i}"] == "NONE"
            assert scaled[1].header[f"TUNIT{i}"] == "Jy"
            assert scaled[1].header[f"CALMETH{i}"] == "MANUAL"
            values = raw[1].data[column]
            assert np.any(values)
            np.testing.assert_allclose(first[1].data[column], values, rtol=2e-7, atol=1e-12)
            np.testing.assert_allclose(scaled[1].data[column], values * factor, rtol=2e-7)


def test_mode_precedence_in_reduce_all(controlled):
    app, starts, gate = controlled
    client, headers = open_online(app)
    entries = [add(client, headers).json["entry"] for _ in range(3)]
    for index in (0, 1):
        entries[index] = call(client, headers, entries[index], action="mode_override", mode="auto",
                              inherit=index == 0).json["entry"]
    gate.set()
    assert submit(client, headers, entries, mode="frequency-switch").status_code == 202
    updates = completed(client, headers)["updates"]
    assert [item["mode"] for item in updates] == ["frequency-switch", "auto", "on-off"]
    assert [starts.get(timeout=1)[1].metadata["observing_mode"] for _ in entries] == [
        "frequency-switch", "auto", "on-off"]


@pytest.fixture
def interactive_wait(monkeypatch):
    waiting = Event()

    class ObservedCondition(review_routes.Condition):
        def wait_for(self, predicate, timeout=None):
            # Observe the bounded interactive wait without replacing the wait.
            if timeout is not None:
                waiting.set()
            return super().wait_for(predicate, timeout)

    monkeypatch.setattr(review_routes, "Condition", ObservedCondition)
    return waiting


@pytest.mark.parametrize("online", [1, 2], indirect=True)
def test_interactive_turn_between_automatic_candidates(interactive_wait, online, monkeypatch):
    app, *_ = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    owner, token = open_online(app)
    entries = [checked(add(owner, token), "entry") for _ in range(2)]
    running, release = Event(), Event()
    order = []
    original = ssddr.ViewWorker.run

    def automatic(batch, reviews, entry, worker, *args):
        order.append(entry.identifier)
        running.set()
        assert release.wait(5)
        return "controlled failure", 422

    def view(worker, directory):
        order.append("interactive")
        return original(worker, directory)

    monkeypatch.setattr(review_routes.Batch, "run", automatic)
    monkeypatch.setattr(ssddr.ViewWorker, "run", view)
    checked(submit(owner, token, entries), "batch", 202)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert running.wait(5)
            future = pool.submit(call, client, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0")
            if app.config["SSDDR_WORKERS"] == 1:
                assert interactive_wait.wait(5)
                checked(call(owner, token, entries[0], "export"), "error", 409, kind="busy")
            else:
                assert checked(future.result(timeout=3), "state") == state
                assert not interactive_wait.is_set()
        finally:
            release.set()
        assert checked(future.result(timeout=3), "state") == state
    assert completed(owner, token)["failed"] == 2
    assert order == [entries[0]["id"], "interactive", entries[1]["id"]]
