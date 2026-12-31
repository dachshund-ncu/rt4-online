"""RT4-114. Disposable pilot checkout, private history and fake user manager."""

import json
import os
from pathlib import Path
import pty
from select import select
import shutil
import subprocess
import sys

import pytest

from rt4_online import maintenance as jobs, maintenance_backup, maintenance_schedule, pilot
from rt4_online.maintenance_config import CONFIG, SWITCHES

SECRET = "never-print-token-81asd"
PROFILE = """backup_enabled=false
restore_test_enabled=false
astronomy_check_enabled=true
astronomy_update_enabled=true
health_check_enabled=true
min_free_bytes=1
"""


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    base = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    for name in pilot.DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("RESTIC_PASSWORD", SECRET)
    monkeypatch.setenv("PATH", str(tmp_path) + ":/usr/bin:/bin")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + str(tmp_path / "no-bus"))
    shutil.copy(base / "start_archive.sh", tmp_path)
    shutil.copytree(base / "deploy/systemd", "deploy/systemd")
    Path(".venv").symlink_to(sys.prefix)
    CONFIG.parent.mkdir()
    Path("fits").mkdir()
    Path("configs/archive.conf").write_text(
        f"RT4_ARCHIVE_ROOT={tmp_path}/fits\nRT4_ARCHIVE_STATE={tmp_path}/state\n")
    CONFIG.write_text(PROFILE)
    CONFIG.chmod(0o600)
    for name in ("systemctl", "loginctl"):
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\necho {SECRET} >&2\necho ActiveState=inactive\n")
        path.chmod(0o700)
    return tmp_path


def cli(*args, expected=1, terminal=False):
    master, slave = pty.openpty()
    try:
        proc = subprocess.run(["./start_archive.sh", "maintenance", *args], timeout=30,
                              stdout=slave if terminal else subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert proc.returncode == expected, proc
        if terminal:
            assert select([master], [], [], 2)[0], "No terminal output"
        output = os.read(master, 8192).decode() if terminal else proc.stdout
        assert SECRET not in output + proc.stderr and "Traceback" not in output + proc.stderr
        return output if terminal and "--json" not in args else json.loads(output)
    finally:
        os.close(slave)
        os.close(master)


def test_profile_b_launcher_and_scheduler(checkout):
    folder = maintenance_schedule.directory()
    CONFIG.chmod(0o644)
    result = cli("install")
    assert result == cli("install", "--json", terminal=True)
    assert result["error"] == "ValueError" and result["reason_code"] == "FILE_MODE"
    assert result["current_mode"] == "0644" and result["required_mode"] == "0600"
    assert result["errors"] == 1 and result["status"] == "ERROR"
    message = cli("install", terminal=True)
    for key in ("field", "action", "effect", "detail", "current_mode", "required_mode"):
        assert result[key] in message
    assert not folder.exists()
    CONFIG.chmod(0o600)
    with pilot.lock(Path("configs/.maintenance-schedule.lock")):
        assert cli("install")["reason_code"] == "BUSY"
    manager = checkout / "systemctl"
    working = manager.read_text()
    manager.write_text(f"#!/bin/sh\necho {SECRET} >&2\nexit 1\n")
    assert cli("install")["reason_code"] == "SYSTEMD_USER_UNAVAILABLE"
    assert not folder.exists()
    manager.write_text(working)
    result = cli("install", "--json", expected=0)
    assert {job for job, row in result["timers"].items() if row["configured"]} == {
        "health", "check-astronomy", "update-astronomy"}
    assert result["scheduler"] == "INACTIVE"
    assert SECRET not in (folder / maintenance_schedule.SERVICE).read_text()
    assert cli("backup", expected=0)["status"] == "DISABLED"
    assert cli("health", expected=0)["jobs"]["backup"] == "DISABLED"


@pytest.mark.parametrize("line, reason", [
    ("recipient = !", "TOML_SYNTAX"), ('backup_enabled = "bad"', "INVALID_BOOLEAN"),
    ("daily = -1", "INVALID_LIMIT"), ("unrecognized = true", "UNKNOWN_SETTING"),
    ('notify = "relative"', "NOTIFY_CONFIG"),
])
def test_bad_toml_never_discloses_input(checkout, line, reason):
    CONFIG.write_text(f'recipient = "{SECRET}"\n{line}\n')
    result = cli("install", "--json")
    assert result["reason_code"] == reason and result["stage"] == "configuration"
    if reason == "TOML_SYNTAX":
        assert result["line"] == 2 and result["column"] > 0
    assert not maintenance_schedule.directory().exists()


def test_file_guards_and_optional_absence(checkout, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(os, "getuid", lambda: CONFIG.stat().st_uid + 1)
        with pytest.raises(ValueError) as error:
            jobs.options()
        assert jobs.diagnostic(error.value)["reason_code"] == "FILE_OWNER"
    with monkeypatch.context() as patch:
        def deny(*args, **kwargs):
            raise PermissionError(SECRET)
        patch.setattr(Path, "read_text", deny)
        with pytest.raises(PermissionError) as error:
            jobs.options()
        info = jobs.diagnostic(error.value)
        assert info["error"] == "PERMISSION_DENIED" and SECRET not in json.dumps(info)
    CONFIG.unlink()
    assert not any(jobs.options()[key] for key in SWITCHES.values())
    assert cli("update-astronomy", "--json", expected=0)["status"] == "DISABLED"
    CONFIG.symlink_to(SECRET)
    assert cli("install")["reason_code"] == "FILE_SYMLINK"
    CONFIG.unlink()
    CONFIG.mkdir()
    assert cli("install")["reason_code"] == "FILE_TYPE"
    assert not maintenance_schedule.directory().exists()


def test_storage_errors_and_redacted_history(checkout, monkeypatch):
    CONFIG.write_text("backup_enabled=true\n")
    missing = cli("backup")
    assert missing["error"] == "SETUP_REQUIRED" and missing["field"] == "mount"
    CONFIG.write_text(f'backup_enabled=true\nmount="{SECRET}"\n')
    assert cli("backup")["reason_code"] == "INVALID_PATH"
    cfg = jobs.settings()
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    monkeypatch.setattr(jobs, "storage_settings", lambda _: maintenance_backup.restic_binary())
    assert jobs.run(cfg, "backup")["reason_code"] == "RESTIC_MISSING"
    cfg.update(backup_enabled=False, health_check_enabled=True, min_free_bytes=1)
    assert not jobs.run(cfg, "health")["errors"]

    def fail(*args):
        raise FileNotFoundError(SECRET)
    monkeypatch.setattr(jobs, "perform", fail)
    report = jobs.run(cfg, "health")
    assert report["error"] == "MISSING_PATH"
    assert SECRET not in json.dumps(report)
    for path in cfg["folder"].glob("*.json"):
        assert SECRET not in path.read_text()


@pytest.mark.parametrize("profile, expected", [
    ("A", set()),
    ("B", {"check-astronomy", "update-astronomy", "health"}),
    ("C", set(SWITCHES)),
    ("D", {"backup"}),
])
def test_documented_profiles(checkout, profile, expected):
    guide = Path(__file__).resolve().parents[1] / "docs/archive-maintenance.md"
    block = guide.read_text().split(f"### {profile} ·", 1)[1].split("```toml", 1)[1].split("```", 1)[0]
    CONFIG.write_text(block)
    cfg = jobs.options()
    assert {job for job in SWITCHES if jobs.enabled(cfg, job)} == expected


def test_setup_json_cancellation_and_no_disclosure(checkout, monkeypatch, capsys):
    from rt4_online import maintenance_setup

    def cancel(cfg):
        print("Setup progress")
        raise EOFError(SECRET)

    monkeypatch.setattr(maintenance_setup, "setup", cancel)
    monkeypatch.setattr(sys, "argv", ["maintenance", "setup", "--json"])
    assert jobs.main() == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["error"] == "CANCELLED"
    assert "Setup progress" in err and SECRET not in out + err


def test_invalid_pilot_root_does_not_disclose_path(checkout):
    Path("configs/archive.conf").write_text(f"RT4_ARCHIVE_ROOT=relative/{SECRET}\n")
    result = cli("status", "--json")
    assert result["reason_code"] == "INVALID_PATH"
    assert result["field"] == "RT4_ARCHIVE_ROOT"
