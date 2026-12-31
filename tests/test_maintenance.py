"""RT4-053. All state, repositories and products are disposable."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

from astropy.io import fits
import pytest

from rt4_online import archive_live, astronomy, maintenance as jobs, maintenance_backup as storage, pilot
from test_molecule import execute
from test_viewer import SAMPLES, amended


@pytest.fixture
def local(tmp_path, monkeypatch, pilot_umask):
    for key in pilot.DEFAULTS:
        monkeypatch.delenv(key, raising=False)
    base = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "fits"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    state = tmp_path / "state"
    configs = tmp_path / "configs"
    mount = tmp_path / "mount"
    work = tmp_path / "work"
    for folder in (state, configs, mount, work):
        folder.mkdir(mode=0o700)
    shutil.copy(base / "uv.lock", tmp_path)
    yaml = configs / "transitions.yaml"
    shutil.copy(base / "configs/transitions.yaml", yaml)
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(yaml))
    monkeypatch.setattr(pilot, "configure_log", lambda *_: None)
    (configs / "archive.conf").write_text(
        f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\n"
        "RT4_ARCHIVE_ALLOW_UPLOADS=1\nRT4_ARCHIVE_ALLOW_REPLACEMENTS=1\n")
    file = configs / "maintenance.toml"
    key = tmp_path / "key"
    key.write_text("test-only-password")
    key.chmod(0o600)
    repo = mount / "repo"
    file.write_text(f'mount="{mount}"\nrepository="{repo}"\npassword_file="{key}"\n'
                    f'work="{work}"\nrepository_id="{"0"*64}"\nmin_free_bytes=1\n')
    file.chmod(0o600)
    cfg = jobs.settings()
    jobs.storage_settings(cfg)
    amended(band, "sample.fits", MOLECULE="ch3oh 6668")
    (band / "flagged_obs.dat").write_text("absent.fits\n")
    index = state / "index.zip"
    archive_live.refresh(root, index)
    return SimpleNamespace(**locals())


def init_repository(local, monkeypatch):
    if not shutil.which("restic"):
        pytest.skip("Install Restic 0.18.1 for storage integration tests")
    cmd = ["restic", "--no-cache", "-r", local.repo, "-p", local.key]
    env = {"PATH": os.environ["PATH"], "TMPDIR": str(local.work)}
    subprocess.run([*cmd, "init"], env=env, check=True)
    local.cfg["repository_id"] = json.loads(subprocess.check_output([*cmd, "cat", "config"], env=env))["id"]
    if local.mount.is_mount() and local.mount.stat().st_dev != local.root.stat().st_dev:
        return local
    # Unit runners may have only one writable filesystem. Exercise the guards separately.
    monkeypatch.setattr(os.path, "ismount", lambda path: path == local.mount)
    monkeypatch.setattr(storage, "check_device", lambda *_: None)
    return local


@pytest.fixture
def backend(local, monkeypatch):
    return init_repository(local, monkeypatch)


def good(cfg, job, selected=None):
    report = jobs.run(cfg, job, selected)
    assert report["status"] in ("OK", "UNCHANGED"), report
    return report


def test_restic_full_incremental_history_and_corruption(backend):
    b = backend
    cfg = b.cfg
    old = good(cfg, "backup")
    assert old["products"] == old["flags"] == 1
    assert old["history_status"] == "EMPTY" and old["history_transactions"] == 0
    assert good(cfg, "backup")["status"] == "UNCHANGED"
    initial = set(b.repo.glob("data/*/*"))
    pilot.run("molecule-report")
    execute(b.state)
    shutil.copy(SAMPLES[1], b.band / "added.fits")
    flags = b.band / "flagged_obs.dat"
    flags.write_text("added.fits\n")
    archive_live.refresh(b.root, b.index)
    second = good(cfg, "backup")
    assert second["history_status"] == "VALID" and second["history_products"] == 1
    assert second["products"] == 2 and second["snapshot"] != old["snapshot"]
    restored = good(cfg, "restore-test")
    assert restored["opened"] == restored["previous"] == 1
    assert restored["history_mode"] == "EVIDENCE_ONLY"
    assert restored["point_utc"] == second["point_utc"]
    (b.band / "added.fits").unlink()
    flags.unlink()
    archive_live.refresh(b.root, b.index)
    assert good(cfg, "backup")["flags"] == 0
    assert good(cfg, "restore-test", old["snapshot"])["previous"] == 0
    assert not flags.exists() and not list(b.work.iterdir())
    assert good(cfg, "retention")["protected"] == old["snapshot"]
    good(cfg, "verify")
    for pack in (next(iter(set(b.repo.glob("data/*/*")) - initial)), next(iter(initial))):
        original = pack.read_bytes()
        pack.chmod(0o600)
        pack.write_bytes(original[:10])
        try:
            assert jobs.run(cfg, "backup")["error"] == "RESTIC_CHECK_FAILED"
            failure = jobs.run(cfg, "restore-test")
            assert failure["error"] == "RESTIC_CHECK_FAILED" and failure["tested"] == old["snapshot"]
        finally:
            pack.write_bytes(original)


def test_wrong_repository_and_partial_backup(backend, monkeypatch):
    cfg = backend.cfg
    assert jobs.run(dict(cfg, repository_id="1" * 64), "backup")["error"] == "WRONG_REPOSITORY"
    original = subprocess.run

    def incomplete(cmd, **kwargs):
        result = original(cmd, **kwargs)
        if "backup" in cmd:
            result.returncode = 3
        return result

    monkeypatch.setattr(subprocess, "run", incomplete)
    partial = jobs.run(cfg, "backup")
    assert partial["error"] == "RESTIC_BACKUP_FAILED" and partial["technical_status"] == "FAILED"
    assert jobs.run(cfg, "restore-test")["error"] == "NO_CHECKED_SNAPSHOT"


def test_targets_and_privacy(local, monkeypatch):
    cfg = local.cfg
    assert jobs.run(cfg, "backup")["error"] == "MOUNT_MISSING"
    assert not local.repo.exists()
    with pytest.raises(storage.Failure, match="TARGET_DEVICE"):
        storage.check_device(cfg, local.mount.stat().st_dev)
    monkeypatch.setattr(os.path, "ismount", lambda _: True)
    assert jobs.run(cfg, "backup")["error"] == "TARGET_DEVICE"
    monkeypatch.setattr(storage, "check_device", lambda *_: None)
    assert jobs.run(dict(cfg, work=local.band), "backup")["error"] == "PATH_OVERLAP"
    local.repo.mkdir()
    local.key.chmod(0o644)
    assert jobs.run(cfg, "backup")["status"] == "ERROR"
    local.file.chmod(0o644)
    with pytest.raises(ValueError):
        jobs.settings()


def test_exclusion_locks_and_pending(local):
    for lock in (archive_live.refresh_lock(local.index),
                 archive_live.publication_lock(local.root, local.index, readonly=True)):
        with lock, pytest.raises(BlockingIOError):
            storage.capture(local.cfg, local.work)
    for suffix in ("flags-pending", "import-pending"):
        pending = local.state / ("index.zip." + suffix)
        pending.write_text("untouched")
        with pytest.raises(ValueError, match="Pending"):
            storage.capture(local.cfg, local.work)
        assert pending.read_text() == "untouched"
        pending.unlink()
    with pilot.lock(local.cfg["folder"] / "storage.lock"):
        assert jobs.run(local.cfg, "backup")["status"] == "ERROR"


def test_disk_permissions_and_redacted_alert(local, monkeypatch):
    cfg = local.cfg
    with pytest.raises(storage.Failure, match="LOW_SPACE"):
        storage.space(local.root, dict(cfg, min_free_bytes=10**30))
    hook = local.tmp_path / "hook"
    hook.write_text("#!/bin/sh\ncat > delivered.json\n")
    hook.chmod(0o700)
    cfg.update(notify=str(hook), recipient="local-sink")

    def denied(*args):
        raise PermissionError("test-only-password")

    monkeypatch.setattr(storage, "repository", denied)
    failed = jobs.run(cfg, "health")
    assert failed["error"] == "PERMISSION_DENIED"
    assert "MISSED_BACKUP" in failed["warnings"] and "BACKUP_TOO_OLD" in failed["warnings"]
    delivered = Path("delivered.json").read_text()
    assert json.loads(delivered)["recipient"] == "local-sink"
    assert "test-only-password" not in delivered + json.dumps(failed)
    assert jobs.read(cfg, "health")["notification"] == "SENT"


def test_retention_protects_latest_and_tested(local):
    def restic(*args, **kwargs):
        if args[0] == "snapshots":
            return [{"time": "today", "id": "latest"}, {"time": "before", "id": "tested"}]
        assert "--dry-run" in args and "--keep-weekly" in args and "8" in args
        return [{"remove": [{"id": name} for name in ("latest", "tested", "older")]}]

    assert storage.retention(local.cfg, restic, "tested")["candidates"] == ["older"]
    assert not storage.retention(local.cfg, restic, None)["candidates"]


def test_active_reduction_staleness_and_reload(local, monkeypatch):
    cfg = local.cfg
    record = dict(root=str(local.root), birth=123)
    monkeypatch.setattr(pilot, "running", lambda _: record)
    monkeypatch.setattr(pilot, "stop", lambda *_: pytest.fail("active reduction interrupted"))
    monkeypatch.setattr(pilot, "start", lambda *_: pytest.fail("unexpected restart"))
    today = jobs.now().timestamp() / 86400 + 40587
    info = dict(ut1_mjd=[40000, today + 10], polar_motion_mjd=[37000, today - 10],
                predictive_start=today - 20, max_age=15, expires="2100-01-01",
                resources={name: "OK" for name in astronomy.resources()})

    def process(active, *, result, **kwargs):
        assert active is record
        result.write_text(json.dumps(info))
        return True

    monkeypatch.setattr(pilot, "astronomy", process)
    checked = jobs.run(cfg, "check-astronomy")
    assert checked["warnings"] == ["STALE_PREDICTIONS"] and checked["status"] == "WARNING"
    info.update(changed=["IERS B"], predictive_start=today - 1)
    assert jobs.run(cfg, "update-astronomy")["warnings"] == ["RELOAD_REQUIRED"]
    info.update(changed=[])
    assert jobs.run(cfg, "update-astronomy")["warnings"] == ["RELOAD_REQUIRED"]
    record["birth"] += 1
    assert good(cfg, "update-astronomy")["status"] == "UNCHANGED"
    info.update(expires="2000-01-01", ut1_mjd=[1, 2], polar_motion_mjd=[3, 4])
    bad = jobs.run(cfg, "check-astronomy")
    assert bad["status"] == "ERROR"
    assert set(bad["warnings"]) == {"LEAPS_EXPIRED", "UT1_COVERAGE", "POLAR_COVERAGE"}
    jobs.save(cfg, "backup", dict(point_utc=(jobs.now() - timedelta(hours=31)).isoformat()))
    assert "BACKUP_TOO_OLD" in jobs.run(cfg, "status")["warnings"]


def test_failed_transfer_rechecks_previous_cache(local, monkeypatch):
    calls = []

    def offline(record, *, result, **kwargs):
        calls.append(kwargs.get("update_tables", False))
        if calls[-1]:
            return False
        result.write_text(json.dumps(dict(ut1_mjd=[40000, 99999], polar_motion_mjd=[37000, 99999],
                                          predictive_start=jobs.now().timestamp() / 86400 + 40587,
                                          max_age=15, expires="2100-01-01",
                                          resources={key: "OK" for key in astronomy.resources()})))
        return True

    monkeypatch.setattr(pilot, "astronomy", offline)
    report = jobs.run(local.cfg, "update-astronomy")
    assert report["error"] == "IERS_UPDATE_FAILED" and report["offline_ok"]
    assert calls == [True, False]
    assert not jobs.read(local.cfg, "reload")


def test_expired_leaps_do_not_mask_other_update_errors(local, monkeypatch):
    cfg = local.cfg
    today = jobs.now().timestamp() / 86400 + 40587
    info = dict(ut1_mjd=[40000, today + 10], polar_motion_mjd=[37000, today - 10],
                predictive_start=today - 1, max_age=15, expires="2000-01-01", changed=[],
                resources={name: "OK" for name in astronomy.resources()})

    def process(record, *, result, **kwargs):
        result.write_text(json.dumps(info))
        return True

    monkeypatch.setattr(pilot, "astronomy", process)
    completed = jobs.run(cfg, "update-astronomy")
    assert completed["unchanged"] and completed["status"] == "WARNING"
    assert completed["warnings"] == ["LEAPS_EXPIRED"] and completed["success"]
    info["ut1_mjd"][1] = today - 1
    failed = jobs.run(cfg, "update-astronomy")
    assert failed["error"] == "ASTRONOMY_INVALID" and failed["success"] == completed["success"]
    assert failed["resources"]["IERS A"] == "ERROR"
    assert failed["warnings"] == ["UT1_COVERAGE", "LEAPS_EXPIRED"]


def test_reject_stale_index_and_symlink_without_recovery(local):
    config = local.cfg
    stage = local.work / "data"
    stage.mkdir()
    flags = local.band / "flagged_obs.dat"
    flags.write_text("changed.fits\n")
    manifest = storage.capture(config, stage)
    with pytest.raises(storage.Failure, match="INDEX_OUT_OF_SYNC"):
        storage.catalogue(stage / "index.zip", local.root, manifest["entries"],
                          storage.load_registry(local.yaml).digest)
    (local.band / "link").symlink_to(local.key)
    with pytest.raises(storage.Failure, match="UNSAFE_ENTRY"):
        storage.capture(config, local.work)


def test_archive_mount_guard_and_independent_astronomy(local, monkeypatch):
    local.file.write_text('backup_enabled=true\nastronomy_check_enabled=true\nmount="/unavailable"\n')
    cfg = jobs.settings()
    assert jobs.run(cfg, "backup")["status"] == "ERROR"
    monkeypatch.setattr(pilot, "astronomy", lambda *args, **kwargs: False)
    assert jobs.run(cfg, "check-astronomy")["error"] == "OFFLINE_INIT_FAILED"


def test_launcher_reads_isolated_pilot_and_cache(local, monkeypatch):
    launcher = shutil.copy(local.base / "start_archive.sh", local.tmp_path)
    (local.tmp_path / ".venv").symlink_to(pilot.sys.prefix)
    cache = local.tmp_path / "empty-cache"
    cache.mkdir()
    monkeypatch.setenv("ASTROPY_CACHE_DIR", str(cache))
    monkeypatch.setenv("ASTROPY_CONFIG_DIR", str(local.tmp_path))
    result = subprocess.run([launcher, "maintenance", "check-astronomy"], capture_output=True, timeout=30)
    assert result.returncode == 1
    assert json.loads(result.stdout)["error"] == "OFFLINE_INIT_FAILED"
    assert not list(cache.rglob("contents"))
    assert not (local.state / "rt4fv.pid").exists()


def test_history_requires_continuity(local):
    pilot.run("molecule-report")
    execute(local.state)
    stage = local.work / "data"
    stage.mkdir()
    storage.capture(local.cfg, stage)
    assert storage.verify_history(stage, str(local.root), local.work)["history_products"] == 1
    (stage / "fits" / local.band.relative_to(local.root) / "sample.fits").write_bytes(b"untracked")
    assert storage.verify_history(stage, str(local.root), local.work)["history_error"] == "HISTORY_HEAD"


def test_molecule_batch_659(local, monkeypatch):
    """Run with -s and TMPDIR on a different device from /tmp to measure a real mount."""
    def size(directory):
        return sum(p.stat().st_size for p in directory.rglob("*") if p.is_file())

    with TemporaryDirectory(dir="/tmp") as target:
        local.mount = Path("/tmp")
        local.repo = Path(target) / "repo"
        local.cfg.update(mount=local.mount, repository=local.repo)
        cfg = init_repository(local, monkeypatch).cfg
        # The fixture already contains one distinct observation.
        with fits.open(SAMPLES[0]) as hdus:
            for i in range(658):
                epoch = (datetime(2020, 1, 1) + timedelta(minutes=i)).isoformat()
                hdus[1].header.update({"DATE-OBS": epoch, "TIME": epoch, "MOLECULE": "ch3oh 6668"})
                hdus.writeto(local.band / f"epoch-{i}.fits", checksum=True)
        started = monotonic()
        pilot.run("molecule-report")
        execute(local.state)
        versions = local.state / "index.zip.versions"
        transaction, = versions.iterdir()
        rows = json.loads((transaction / "manifest.json").read_bytes())["observations"]
        assert len({r["previous"]["mjd_utc"] for r in rows}) == len(rows) == 659
        metrics = dict(normalization_seconds=round(monotonic() - started, 3), fits_bytes=size(local.root),
                       versions_bytes=size(versions), separate_device=local.mount.stat().st_dev != local.root.stat().st_dev)
        checked = good(cfg, "backup")
        assert checked["history_status"] == "VALID" and checked["history_transactions"] == 1
        assert checked["history_products"] == checked["products"] == 659
        metrics.update(checked_repo_bytes=size(local.repo))
        restored = good(cfg, "restore-test")
        assert restored["snapshot"] == checked["snapshot"]
        assert restored["previous"] == restored["products"] == restored["history_products"] == 659
        assert restored["opened"] == 1
        # Only the disposable transaction is damaged.
        (transaction / "outcome.json").rename(local.work / "held-outcome")
        rescue = jobs.run(cfg, "backup")
        assert rescue["status"] == "ERROR" and rescue["history_status"] == "INCOMPLETE"
        assert rescue["last_snapshot"] == checked["snapshot"] and rescue["technical_status"] == "OK"
        with storage.repository(cfg) as (restic, _):
            degraded, = restic("snapshots", "--tag", "rt4-degraded", json_output=True)
            assert degraded["id"] == rescue["last_degraded_snapshot"]
            assert "rt4-checked" not in degraded["tags"]
            assert storage.select_snapshot(restic, None)["id"] == checked["snapshot"]
        metrics.update(rescue_repo_bytes=size(local.repo), checked=checked, restore=restored, degraded=rescue)
        print("RT4-053 batch", json.dumps(metrics, sort_keys=True))


def normalize(local):
    pilot.run("molecule-report")
    execute(local.state)
    return next((local.state / "index.zip.versions").iterdir())


def verify_capture(local):
    with TemporaryDirectory(dir=local.work) as temp:
        data = Path(temp) / "data"
        data.mkdir()
        storage.capture(local.cfg, data)
        return storage.verify_history(data, str(local.root), Path(temp))


@pytest.mark.parametrize("damage, expected", [
    ("manifest.json", "INCOMPLETE"), ("outcome.json", "INCOMPLETE"), ("original", "INCOMPLETE"),
    ("orphan", "INCOMPLETE"), ("staging", "INCOMPLETE"), ("json", "CORRUPT"),
    ("mismatched-id", "CORRUPT"), ("outcome", "CORRUPT"), ("original-bytes", "CORRUPT"),
    ("sha256", "CORRUPT"), ("duplicate", "CORRUPT"), ("head", "CORRUPT"),
])
def test_history_defects(local, damage, expected):
    folder = normalize(local)
    manifest = folder / "manifest.json"
    original = next(folder.glob("*.fits"))
    if damage.endswith(".json"):
        (folder / damage).unlink()
    elif damage == "original":
        original.unlink()
    elif damage == "orphan":
        shutil.copy(original, folder / "extra.fits")
    elif damage == "staging":
        (folder.parent / ("b" * 32)).mkdir()
    elif damage == "json":
        manifest.write_bytes(b'{"transaction":')
    elif damage == "original-bytes":
        original.write_bytes(b"truncated")
    elif damage == "outcome":
        path = folder / "outcome.json"
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()), outcome="unknown")))
    else:
        doc = json.loads(manifest.read_bytes())
        row = doc["observations"][0]
        if damage == "mismatched-id":
            doc["transaction"] = "0" * 32
        elif damage == "duplicate":
            doc["observations"].append(row)
        else:
            row["previous" if damage == "sha256" else "new"]["sha256"] = "a" * 64
        manifest.write_text(json.dumps(doc))
    before = storage.inventory(folder.parent)
    assert verify_capture(local)["history_status"] == expected
    assert storage.inventory(folder.parent) == before


def test_normalization_restore_chain(local):
    original = (local.band / "sample.fits").read_bytes()
    first = normalize(local)
    execute(local.state, restore=first.name)
    assert (local.band / "sample.fits").read_bytes() == original
    execute(local.state)
    history = verify_capture(local)
    assert history["history_status"] == "VALID"
    assert history["history_transactions"] == history["history_products"] == 3
    manifest = first / "manifest.json"
    doc = json.loads(manifest.read_bytes())
    doc["observations"][0]["new"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(doc))
    assert verify_capture(local)["history_error"] == "HISTORY_CHAIN"


def test_rollback_does_not_advance_history(local, monkeypatch):
    from rt4_online import archive_replacement

    pilot.run("molecule-report")
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("failed after installation")

        patch.setattr(archive_replacement, "validate_generation", fail)
        with pytest.raises(OSError, match="failed after installation"):
            execute(local.state)
    result = verify_capture(local)
    assert result["history_status"] == "VALID" and result["history_products"] == 1
    pilot.run("molecule-report")
    execute(local.state)
    result = verify_capture(local)
    assert result["history_status"] == "VALID" and result["history_products"] == 2


@pytest.mark.parametrize("field", ["backup", "destination"])
def test_unsafe_history_stops_before_transfer(local, field):
    folder = normalize(local)
    (folder.parent / ("0" * 32)).mkdir()  # Earlier incomplete staging must not mask a hazard.
    path = folder / "manifest.json"
    doc = json.loads(path.read_bytes())
    doc["observations"][0][field] = "../../../secret.fits"
    path.write_text(json.dumps(doc))
    with pytest.raises(storage.Failure, match="HISTORY_PATH"):
        storage.backup(local.cfg, lambda *_: pytest.fail("unsafe transfer"), local.work, {})


def test_rescue_retry_repair_and_default_restore(backend, monkeypatch, capsys):
    b = backend
    folder = normalize(b)
    cfg = b.cfg
    valid = good(cfg, "backup")
    tested = good(cfg, "restore-test")
    outcome = folder / "outcome.json"
    original = outcome.read_bytes()
    outcome.unlink()
    hook = b.tmp_path / "notify"
    hook.write_text("#!/bin/sh\ncat > alert.json\n")
    hook.chmod(0o700)
    cfg.update(notify=str(hook), recipient="file")
    failed = jobs.run(cfg, "backup")
    assert failed["error"] == "HISTORY_REVIEW_REQUIRED" and failed["technical_status"] == "OK"
    assert failed["history_status"] == "INCOMPLETE" and not failed["reused"]
    degraded = failed["last_degraded_snapshot"]
    assert degraded != valid["snapshot"] and not outcome.exists()
    for key in ("success", "point_utc", "last_snapshot"):
        assert failed[key] == valid[key]
    assert jobs.read(cfg, "restore-test") == tested
    status = jobs.run(cfg, "status")
    assert "HISTORY_REVIEW_REQUIRED" in status["warnings"]
    assert status["last_degraded_snapshot"] == degraded
    assert status["last_snapshot"] == status["last_restore"] == valid["snapshot"]
    alert = Path("alert.json").read_text()
    assert json.loads(alert)["last_degraded_snapshot"] == degraded
    assert "sample.fits" not in alert and "test-only-password" not in alert and str(b.root) not in alert
    monkeypatch.setattr(jobs, "settings", lambda: cfg)
    monkeypatch.setattr(pilot.sys, "argv", ["maintenance", "backup"])
    capsys.readouterr()
    assert jobs.main() == jobs.DEGRADED_EXIT
    retry = json.loads(capsys.readouterr().out)
    assert retry["reused"] and retry["last_degraded_snapshot"] == degraded
    unit = (b.base / "deploy/systemd/rt4-maintenance@.service").read_text()
    assert f"RestartPreventExitStatus={jobs.DEGRADED_EXIT}" in unit.splitlines()
    with storage.repository(cfg) as (restic, _):
        rescue, = restic("snapshots", "--tag", "rt4-degraded", json_output=True)
        assert rescue["id"] == degraded
        with pytest.raises(storage.Failure, match="NO_CHECKED_SNAPSHOT"):
            storage.select_snapshot(restic, degraded)
    assert good(cfg, "restore-test")["snapshot"] == valid["snapshot"]
    outcome.write_bytes(original)
    repaired = good(cfg, "backup")
    assert repaired["history_status"] == "VALID" and repaired["last_snapshot"] == valid["snapshot"] and repaired["unchanged"]
    assert repaired["last_degraded_snapshot"] == degraded
    assert good(cfg, "restore-test")["snapshot"] == repaired["snapshot"]


def test_repeated_archive_replacement(local):
    from test_archive_import import Client
    from test_archive_replacement import change
    from test_archive_write import pilot_app

    app = pilot_app((local.root, local.index, local.band), ARCHIVE_ALLOW_UPLOADS=True,
                    ARCHIVE_ALLOW_REPLACEMENTS=True)
    try:
        for i in range(3):
            user = Client(app)
            key = user.add(change(local.tmp_path, number=i))
            user.review()
            assert user.confirm(key, confirm="replace").status_code == 200
    finally:
        app.extensions["imports"].close()
    result = verify_capture(local)
    assert result["history_status"] == "VALID"
    assert result["history_products"] == result["history_transactions"] == 3


def test_history_and_transfer_outside_both_locks(local, monkeypatch):
    folder = normalize(local)
    original = storage.verify_history
    checked = []

    def validate(data, root, scratch):
        with archive_live.refresh_lock(local.index), archive_live.publication_lock(local.root, local.index, readonly=True):
            assert (data / "index.zip.versions" / folder.name).is_dir()
            assert not scratch.is_relative_to(data.parent)
            checked.append("history")
            return original(data, root, scratch)

    def transfer(*args, **kwargs):
        with archive_live.refresh_lock(local.index), archive_live.publication_lock(local.root, local.index, readonly=True):
            if args[0] == "snapshots":
                return []
            checked.append(args[0])
            raise storage.Failure("RESTIC_BACKUP_FAILED")

    monkeypatch.setattr(storage, "verify_history", validate)
    with pytest.raises(storage.Failure, match="RESTIC_BACKUP_FAILED"):
        storage.backup(local.cfg, transfer, local.work, {})
    assert checked == ["history", "backup"]


def test_restore_needs_original_transaction(local):
    first = normalize(local)
    execute(local.state, restore=first.name)
    first.rename(local.tmp_path / "held-transaction")
    assert verify_capture(local)["history_status"] == "INCOMPLETE"


def test_disabled_and_independent_switches(local, monkeypatch, capsys):
    from rt4_online.maintenance_config import SWITCHES, enabled, options

    assert all(enabled(local.cfg, j) for j in SWITCHES)
    local.file.unlink()
    assert not any(enabled(options(), j) for j in SWITCHES)
    monkeypatch.setattr(pilot.sys, "argv", ["maintenance", "backup"])
    assert jobs.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "DISABLED"
    local.file.write_text('backup_enabled="false"')
    local.file.chmod(0o600)
    with pytest.raises(storage.Failure, match="INVALID_BOOLEAN"):
        options()
    for chosen, switch in SWITCHES.items():
        local.file.write_text(switch + "=true")
        cfg = jobs.settings()
        for job in SWITCHES:
            if job != chosen:
                assert jobs.run(cfg, job)["status"] == "DISABLED"
                assert not jobs.read(cfg, job)
            else:
                assert enabled(cfg, job)
    local.file.write_text('backup_enabled=false\nrestore_test_enabled=false\nrepository=1\n')
    monkeypatch.setattr(jobs, "storage_settings", lambda *_: pytest.fail("disabled storage"))
    jobs.save(cfg, "backup", dict(status="ERROR", success="2000-01-01T00:00:00+00:00"))
    cfg = jobs.settings()
    assert good(cfg, "status")["jobs"]["backup"] == "DISABLED"
    assert jobs.run(cfg, "backup")["status"] == "DISABLED"
    assert jobs.read(cfg, "backup")["status"] == "ERROR"
    cfg.update(astronomy_check_enabled=True, astronomy_update_enabled=True, health_check_enabled=True)
    for job in ("health", "status"):
        result = jobs.run(cfg, job)
        assert not result["errors"]
        assert not any("BACKUP" in w or "RESTORE" in w for w in result["warnings"])
    assert not jobs.run(cfg, "check-astronomy").get("error") == "SETUP_REQUIRED"


def test_month_coverage_and_semantic_index(local, monkeypatch):
    from zipfile import ZipFile
    from contextlib import contextmanager

    cfg = local.cfg
    clock = jobs.now()
    monkeypatch.setattr(jobs, "now", lambda: clock)
    capture = storage.capture

    def daily(*args):
        return dict(capture(*args), point_utc=clock.isoformat())

    monkeypatch.setattr(storage, "capture", daily)
    items, manifests, checks = [], {}, []

    def restic(*args, **kwargs):
        if args[0] == "snapshots":
            return items[-1:]
        if args[0] == "backup":
            key = str(len(items))
            manifests[key] = (kwargs["cwd"] / "manifest.json").read_bytes()
            items.append(dict(id=key, time=clock.isoformat(), tags=[args[4]]))
        if args[0] == "tag":
            items[-1]["tags"].append(args[2])
        if args[0] == "dump":
            return manifests[args[1]]
        if args[0] == "check":
            assert args == ("check", "--read-data")
            checks.append(clock)

    @contextmanager
    def repository(cfg):
        yield restic, local.mount

    monkeypatch.setattr(storage, "repository", repository)
    first = good(cfg, "backup")
    with ZipFile(local.index) as z:
        members = {n: z.read(n) for n in z.namelist()}
    info = json.loads(members["index.json"])
    info["generated_utc"] = "2024-01-02T00:00:00Z"
    members["index.json"] = json.dumps(info)
    with ZipFile(local.index, "w") as z:
        for name, value in members.items():
            z.writestr(name, value)
    for day in range(30):
        clock += timedelta(days=1)
        result = good(cfg, "backup")
        assert result["unchanged"] and result["snapshot"] == first["snapshot"]
        assert result["point_utc"] == first["point_utc"]
    assert len(items) == 1 and len(checks) == 31
    status = jobs.run(cfg, "status")
    assert status["coverage_age_hours"] == 0 and status["backup_age_hours"] == 720
    assert "BACKUP_TOO_OLD" not in status["warnings"]
    clock += timedelta(hours=31)
    good(cfg, "verify")
    assert {"MISSED_BACKUP", "BACKUP_TOO_OLD"} <= set(jobs.run(cfg, "status")["warnings"])
    (local.band / "added-folder").mkdir()
    assert "UNPROTECTED_CHANGES" in jobs.run(cfg, "health")["warnings"]
    (local.band / "added-folder").rmdir()
    manifests["0"] = b"{}"
    assert not good(cfg, "backup")["unchanged"]
    for path in (local.yaml, local.configs / "archive.conf"):
        with path.open("a") as out:
            out.write("\n# configuration change\n")
        assert not good(cfg, "backup")["unchanged"]
    local.band.chmod(0o750 if local.band.stat().st_mode & 0o777 != 0o750 else 0o700)
    assert not good(cfg, "backup")["unchanged"]
    items.clear()
    assert jobs.run(cfg, "status")["error"] == "NO_CHECKED_SNAPSHOT"
    assert not good(cfg, "backup")["unchanged"]


def test_setup_recovery_and_browsing(local, monkeypatch, capsys):
    from rt4_online import maintenance_recovery as recovery, maintenance_setup as setup

    if not shutil.which("restic"):
        pytest.skip("Restic integration")
    monkeypatch.setenv("HOME", str(local.tmp_path / "home"))
    monkeypatch.setattr(os.path, "ismount", lambda p: p == local.mount)
    monkeypatch.setattr(storage, "check_device", lambda *_: None)
    monkeypatch.setattr(setup, "confirm", lambda *_: True)
    local.file.write_text(f'backup_enabled=true\nbackup_directory="{local.mount}"\nmin_free_bytes=1\n')
    before = local.file.read_bytes()
    password = Path.home() / ".config/rt4/restic-password"
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "only-for-local-lab")
    setup.provision(jobs.settings())
    identity = jobs.read(local.cfg, "repository")
    assert password.stat().st_mode & 0o777 == 0o600 and password.parent.stat().st_mode & 0o777 == 0o700
    inode = password.stat().st_ino
    setup.provision(jobs.settings())
    assert password.stat().st_ino == inode
    password.unlink()
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "incorrect-password")
    with pytest.raises(storage.Failure, match="WRONG_PASSWORD"):
        setup.provision(jobs.settings())
    assert not password.exists()
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "only-for-local-lab")
    setup.provision(jobs.settings())
    assert jobs.read(local.cfg, "repository") == identity and local.file.read_bytes() == before
    assert "only-for-local-lab" not in str(capsys.readouterr()) + local.file.read_text()
    cfg = jobs.settings()
    snapshot = good(cfg, "backup")["snapshot"]
    good(dict(cfg, backup_enabled=False, restore_test_enabled=True), "restore-test")
    with storage.repository(cfg) as (restic, _):
        rows = recovery.listing(cfg, restic)
        assert rows[0]["latest"] and rows[0]["tested"] and rows[0]["id"] == snapshot
        assert recovery.choose(rows, snapshot[:8], False)["id"] == snapshot
        monkeypatch.chdir(local.configs)
        monkeypatch.setattr(recovery.sys.stdin, "isatty", lambda: False)
        for i, include in enumerate((None, "109.871+2.114/m_band/sample.fits", "109.871+2.114/m_band")):
            dest = Path.home() / ("extraction " + str(i))
            args = SimpleNamespace(target=dest, snapshot=None, include=include)
            result = recovery.manual_restore(cfg, restic, args)
            assert result["snapshot"] == snapshot
            assert (dest / "data/fits/109.871+2.114/m_band/sample.fits").read_bytes() == (local.band / "sample.fits").read_bytes()
            if i == 1:
                assert result["files"] == 1
            with pytest.raises(storage.Failure, match="NEW_TARGET"):
                recovery.destination(cfg, dest)
        monkeypatch.setattr(recovery.sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(recovery, "confirm", lambda *_: False)
        args.snapshot, args.target = snapshot, Path.home() / "cancelled"
        with pytest.raises(storage.Failure, match="CANCELLED"):
            recovery.manual_restore(cfg, restic, args)
        assert not args.target.exists()
    Path(identity["repository"]).rename(local.mount / "held")
    with pytest.raises(storage.Failure, match="KNOWN_REPOSITORY_MISSING"):
        setup.provision(jobs.settings())


def test_setup_and_recovery_guards(local, monkeypatch):
    from rt4_online import maintenance_recovery as recovery, maintenance_setup as setup

    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: False)
    with pytest.raises(storage.Failure, match="TTY_REQUIRED"):
        setup.setup(local.cfg)
    for answers in ([""], ["one", "two"]):
        monkeypatch.setattr(setup.getpass, "getpass", lambda _: answers.pop(0))
        with pytest.raises(storage.Failure, match="PASSWORD"):
            setup.prompt_password(True)
    with pytest.raises(FileExistsError):
        setup.exclusive_file(local.file, b"")
    for path in (local.root, local.state / "dir", local.mount, local.work):
        with pytest.raises(storage.Failure):
            recovery.destination(local.cfg, path)
    for name in ("../escape", "/absolute", "foo/*"):
        with pytest.raises(storage.Failure):
            recovery.scope({}, name)
    monkeypatch.setattr(os, "access", lambda *_: False)
    with pytest.raises(storage.Failure, match="FUSE_UNAVAILABLE"):
        recovery.mount(local.cfg, None, None)
    with pytest.raises(storage.Failure, match="NO_OWNED_MOUNT"):
        recovery.unmount(local.cfg)


def test_user_schedule_lifecycle(local, monkeypatch):
    from rt4_online import maintenance_schedule as schedule

    checkout = local.tmp_path / "test checkout 100%"
    shutil.copytree(local.base / "deploy/systemd", checkout / "deploy/systemd")
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(local.tmp_path / "xdg home"))
    calls = []
    active = set()

    def command(*args, optional=False):
        calls.append(args)
        if args[0] == "loginctl":
            return "no"
        if args[1] == "--user":
            if args[2] == "enable":
                active.add(args[-1])
            if args[2] == "disable":
                active.discard(args[-1])
            if args[2] == "show" and args[3] in active:
                return "ActiveState=active\nNextElapseUSecRealtime=tomorrow"
        return "ActiveState=inactive"

    monkeypatch.setattr(schedule, "command", command)
    cfg = dict(local.cfg, backup_enabled=False)
    for _ in range(2):
        result = schedule.manage(cfg, "install")
        assert not active and result["linger"] == "DISABLED"
    folder = schedule.directory()
    service = folder / schedule.SERVICE
    text = service.read_text()
    assert "test checkout 100%%" in text and "User=" not in text and "/etc/" not in text
    assert "RestartPreventExitStatus=65" in text and "sudo" not in text and ".local/bin" in text
    result = schedule.manage(cfg, "enable")
    assert result["scheduler"] == "ACTIVE" and len(active) == 4
    assert result["timers"]["health"]["next"] == "tomorrow"
    cfg.update(backup_enabled=True)
    schedule.manage(cfg, "enable")
    assert len(active) == 5
    schedule.manage(cfg, "disable")
    assert not active
    service.write_text("foreign")
    with pytest.raises(storage.Failure, match="FOREIGN_UNIT"):
        schedule.manage(cfg, "uninstall")
    assert service.read_text() == "foreign"
    service.write_text(text)
    for _ in range(2):
        schedule.manage(cfg, "uninstall")
        assert not list(folder.iterdir())
    monkeypatch.setattr(schedule, "command", lambda *args, **kw: "yes" if args[0] == "loginctl" else None)
    result = schedule.schedule(cfg)
    assert result["scheduler"] == "UNAVAILABLE" and result["linger"] == "ENABLED"
    with pytest.raises(storage.Failure, match="SYSTEMD_USER_UNAVAILABLE"):
        schedule.manage(cfg, "install")


def test_foreign_mount_identity(local, monkeypatch):
    from rt4_online import maintenance_recovery as recovery

    jobs.save(local.cfg, "mount", dict(pid=1001, birth=10, path="/test mount", identity="42"))
    monkeypatch.setattr(recovery, "mount_id", lambda _: "43")
    with pytest.raises(storage.Failure, match="NO_OWNED_MOUNT"):
        recovery.unmount(local.cfg)
    sequence = iter(("42", None))
    monkeypatch.setattr(recovery, "mount_id", lambda _: next(sequence))
    signals = []
    process = SimpleNamespace(create_time=lambda: 10, uids=lambda: SimpleNamespace(effective=os.getuid()),
                              cmdline=lambda: ["restic", "mount", "/test mount"],
                              send_signal=signals.append, wait=lambda timeout: None)
    monkeypatch.setattr(recovery.psutil, "Process", lambda pid: process)
    recovery.unmount(local.cfg)
    assert signals == [recovery.signal.SIGINT]


def test_setup_astro_only_and_cancel(local, monkeypatch):
    from rt4_online import maintenance_schedule as schedule, maintenance_setup as setup

    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(schedule, "availability", lambda: {"diagnostic": "unavailable"})
    monkeypatch.setattr(storage, "restic_binary", lambda: pytest.fail("disabled Restic"))
    local.file.unlink()
    answers = iter([False, True, True, True, False, False, True])
    monkeypatch.setattr(setup, "confirm", lambda *_: next(answers))
    with pytest.raises(storage.Failure, match="CANCELLED"):
        setup.setup(jobs.settings())
    assert not local.file.exists()
    setup.setup(jobs.settings())
    cfg = jobs.settings()
    assert cfg["astronomy_update_enabled"] and cfg["astronomy_check_enabled"] and cfg["health_check_enabled"]
    assert not cfg["backup_enabled"] and not cfg["restore_test_enabled"]
    assert local.file.stat().st_mode & 0o777 == 0o600
    before = local.file.stat().st_mtime_ns
    setup.setup(cfg)
    assert local.file.stat().st_mtime_ns == before


def test_setup_refuses_unsafe_storage(local, monkeypatch):
    from rt4_online import maintenance_setup as setup

    cfg = dict(local.cfg)
    del cfg["repository_id"]
    monkeypatch.setattr(storage, "restic_binary", lambda: "unused")
    with pytest.raises(storage.Failure, match="MOUNT_MISSING"):
        setup.provision(cfg)
    monkeypatch.setattr(os.path, "ismount", lambda path: path == local.mount)
    monkeypatch.setattr(storage, "check_device", lambda *_: None)
    monkeypatch.setattr(setup, "confirm", lambda *_: False)
    with pytest.raises(storage.Failure, match="CANCELLED"):
        setup.provision(cfg)
    assert not local.repo.exists()
    local.repo.mkdir()
    (local.repo / "unrelated").touch()
    with pytest.raises(storage.Failure, match="INVALID_REPOSITORY"):
        setup.provision(cfg)
    link = local.tmp_path / "linked"
    link.symlink_to(local.key)
    with pytest.raises(storage.Failure, match="INVALID_PATH"):
        setup.provision(dict(cfg, password_file=link))
    with pytest.raises(storage.Failure, match="PATH_OVERLAP"):
        setup.provision(dict(cfg, password_file=local.root / "key"))


def test_fuse_foreground_interrupt(local, monkeypatch):
    from rt4_online import maintenance_recovery as recovery

    target = local.tmp_path / "view"
    monkeypatch.chdir(local.configs)
    monkeypatch.setattr(os, "access", lambda *_: True)
    monkeypatch.setattr(shutil, "which", lambda *_: "test")
    monkeypatch.setattr(recovery, "mount_id", lambda _: "42")
    signals = []

    class Child:
        pid = os.getpid()

        def poll(self):
            return None

        def send_signal(self, value):
            signals.append(value)

        def wait(self):
            if not signals:
                assert jobs.read(local.cfg, "mount")["identity"] == "42"
                raise KeyboardInterrupt

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    def restic(*args, foreground):
        assert args == ("mount", target) and foreground
        assert target.stat().st_mode & 0o777 == 0o700
        return Child()

    with pytest.raises(KeyboardInterrupt):
        recovery.mount(local.cfg, restic, target)
    assert signals == [recovery.signal.SIGINT]
    assert not target.exists() and not jobs.read(local.cfg, "mount")
