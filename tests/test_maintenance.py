"""RT4-053. All state, repositories and products are disposable."""

from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from rt4_online import archive_live, astronomy, maintenance as jobs, maintenance_backup as storage, pilot
from test_molecule import execute
from test_viewer import SAMPLES, amended


@pytest.fixture
def local(tmp_path, monkeypatch):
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


@pytest.fixture
def backend(local, monkeypatch):
    if not shutil.which("restic"):
        pytest.skip("Install Restic 0.18.1 for storage integration tests")
    cmd = ["restic", "--no-cache", "-r", local.repo, "-p", local.key]
    env = {"PATH": os.environ["PATH"], "TMPDIR": str(local.work)}
    subprocess.run([*cmd, "init"], env=env, check=True)
    local.cfg["repository_id"] = json.loads(subprocess.check_output([*cmd, "cat", "config"], env=env))["id"]
    # Unit runners may have only one writable filesystem. Exercise the guards separately.
    monkeypatch.setattr(os.path, "ismount", lambda path: path == local.mount)
    monkeypatch.setattr(storage, "check_device", lambda *_: None)
    return local


def good(cfg, job, selected=None):
    report = jobs.run(cfg, job, selected)
    assert report["status"] in ("OK", "UNCHANGED"), report
    return report


def test_restic_full_incremental_history_and_corruption(backend):
    b = backend
    cfg = b.cfg
    old = good(cfg, "backup")
    assert old["products"] == old["flags"] == 1
    assert good(cfg, "backup")["status"] == "UNCHANGED"
    initial = set(b.repo.glob("data/*/*"))
    pilot.run("molecule-report")
    execute(b.state)
    shutil.copy(SAMPLES[1], b.band / "added.fits")
    flags = b.band / "flagged_obs.dat"
    flags.write_text("added.fits\n")
    archive_live.refresh(b.root, b.index)
    second = good(cfg, "backup")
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
    assert jobs.run(cfg, "backup")["error"] == "RESTIC_BACKUP_FAILED"
    assert jobs.run(cfg, "restore-test")["error"] == "NO_CHECKED_SNAPSHOT"


def test_targets_and_privacy(local, monkeypatch):
    cfg = local.cfg
    assert jobs.run(cfg, "backup")["error"] == "MOUNT_MISSING"
    assert not local.repo.exists()
    with pytest.raises(storage.Failure, match="TARGET_DEVICE"):
        storage.check_device(cfg, local.mount.stat().st_dev)
    monkeypatch.setattr(os.path, "ismount", lambda _: True)
    assert jobs.run(cfg, "backup")["error"] == "MISSING_PATH"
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
    local.file.write_text('mount="/unavailable"\n')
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
    assert storage.verify_history(stage, str(local.root), local.work) == 1
    (stage / "fits" / local.band.relative_to(local.root) / "sample.fits").write_bytes(b"untracked")
    with pytest.raises(storage.Failure, match="HISTORY_HEAD"):
        storage.verify_history(stage, str(local.root), local.work)
