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
def checkout(tmp_path, monkeypatch, pilot_umask):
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


@pytest.mark.parametrize("setting, reason, field, legacy", [
    ("RT4_ARCHIVE_REFRESH_INTERVAL=oops", "INVALID_REFRESH_INTERVAL", "RT4_ARCHIVE_REFRESH_INTERVAL", "ValueError"),
    ("RT4_ARCHIVE_MAX_UPLOAD_FILES=10001", "INVALID_UPLOAD_LIMIT", "RT4_ARCHIVE_MAX_UPLOAD_FILES", "ArchiveConfigError"),
    ("RT4_ARCHIVE_PORT=", "ARCHIVE_EMPTY", "RT4_ARCHIVE_PORT", "ValueError"),
    (SECRET + "=1", "ARCHIVE_UNKNOWN_KEY", "configs/archive.conf", "ValueError"),
    ("bad " + SECRET, "ARCHIVE_SYNTAX", "configs/archive.conf", "ValueError"),
    ("RT4_ARCHIVE_HOST=$(" + SECRET + ")", "ARCHIVE_LITERAL", "RT4_ARCHIVE_HOST", "ValueError"),
    ("RT4_ARCHIVE_ROOT=" + SECRET, "INVALID_PATH", "RT4_ARCHIVE_ROOT", "ValueError"),
    ("RT4_ARCHIVE_STATE=" + SECRET, "INVALID_PATH", "RT4_ARCHIVE_STATE", "ValueError"),
])
def test_archive_setting(checkout, setting, reason, field, legacy):
    path = Path("configs/archive.conf")
    path.write_text(path.read_text() + setting + "\n")
    with pytest.raises(ValueError) as caught:
        jobs.settings()
    diagnostic = jobs.diagnostic(caught.value)
    assert diagnostic["source"] == "file" and diagnostic["line"] == 3
    assert diagnostic["field"] == field and diagnostic["reason_code"] == reason
    assert diagnostic["stage"] == "configuration" and diagnostic["error"] == legacy
    result = cli("status", "--json")
    assert result == dict(diagnostic, job="status", status="ERROR", errors=1)
    assert str(checkout) not in json.dumps(result)
    if field != "RT4_ARCHIVE_ROOT":
        assert "RT4_ARCHIVE_ROOT" not in result["action"]
    if reason == "INVALID_REFRESH_INTERVAL":
        message = cli("status", terminal=True)
        assert "Line 3." in message and field in message and "nonnegative integer in seconds" in message


@pytest.mark.parametrize("field, value, reason", [
    ("RT4_ARCHIVE_REFRESH_INTERVAL", SECRET, "INVALID_REFRESH_INTERVAL"),
    ("RT4_ARCHIVE_MAX_UPLOAD_FILES", "0", "INVALID_UPLOAD_LIMIT"),
    ("RT4_ARCHIVE_ROOT", SECRET, "INVALID_PATH"),
    ("RT4_ARCHIVE_STATE", SECRET, "INVALID_PATH"),
    ("RT4_ARCHIVE_HOST", "", "ARCHIVE_EMPTY"),
])
def test_archive_environment(checkout, monkeypatch, field, value, reason):
    monkeypatch.setenv(field, value)
    result = cli("status", "--json")
    assert result["source"] == "environment" and "line" not in result
    assert result["field"] == field and result["reason_code"] == reason
    assert result["stage"] == "configuration"


def test_archive_parser_origins_and_defaults():
    key = "RT4_ARCHIVE_REFRESH_INTERVAL"
    text = f"{key}=0\n# comment\n{key}=-1"
    with pytest.raises(ValueError) as caught:
        pilot.parse_configuration(None, text, {})
    assert jobs.diagnostic(caught.value)["line"] == 3
    origins = {}
    values = pilot.parse_configuration(None, text, {key: "0"}, origins=origins)
    assert values == dict(pilot.DEFAULTS, RT4_ARCHIVE_REFRESH_INTERVAL="0")
    assert origins[key] == ("environment", None)
    for field in pilot.DEFAULTS:
        with pytest.raises(ValueError) as caught:
            pilot.parse_configuration(None, "", {field: ""})
        result = jobs.diagnostic(caught.value)
        assert result["field"] == field and result["source"] == "environment"


def test_archive_files_and_missing_root(checkout, monkeypatch):
    path = Path("configs/archive.conf")
    path.unlink()
    result = cli("status", "--json")
    assert result["error"] == "ARCHIVE_CONFIG" and result["field"] == "RT4_ARCHIVE_ROOT"
    path.symlink_to(checkout / SECRET)
    assert cli("status", "--json")["reason_code"] == "ARCHIVE_TARGET"
    path.unlink()
    path.mkdir()
    assert cli("status", "--json")["reason_code"] == "ARCHIVE_FILE_TYPE"
    path.rmdir()
    path.write_bytes(b"\xff")
    assert cli("status", "--json")["reason_code"] == "CONFIG_ENCODING"

    def denied(*args, **kwargs):
        raise PermissionError(SECRET)

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(ValueError) as caught:
        pilot.configuration()
    result = jobs.diagnostic(caught.value)
    assert result["reason_code"] == "ARCHIVE_READ" and SECRET not in json.dumps(result)


def test_archive_state_location_and_permissions(checkout):
    path = Path("configs/archive.conf")
    state = checkout / "state"
    state.mkdir()
    state.chmod(0o755)
    result = cli("status", "--json")
    assert result["reason_code"] == "STATE_PERMISSIONS" and result["line"] == 2
    for target in (checkout, checkout / "fits" / SECRET):
        path.write_text(f"RT4_ARCHIVE_ROOT={checkout}/fits\nRT4_ARCHIVE_STATE={target}\n")
        result = cli("status", "--json")
        assert result["reason_code"] == "STATE_OVERLAP" and result["field"] == "RT4_ARCHIVE_STATE"


STATE_NAMES = (
    "operation.lock", "server.lock", "rt4fv.pid", "index.zip", "index.zip.flags-pending",
    "index.zip.refresh.lock", "index.zip.import-pending", "refresh.json",
    "rt4fv.log", "rt4fv.log.1", "refresh.log", "refresh.log.4",
)


def state_failure(checkout, resource, reason, kind="file"):
    result = cli("status", "--json")
    message = cli("status", terminal=True)
    assert result["status"] == "ERROR" and result["errors"] == 1
    assert result["stage"] == "file access" and result["field"] == "RT4_ARCHIVE_STATE"
    assert result["resource"] == resource and result["resource_type"] == kind
    assert result["reason_code"] == reason
    assert f"{kind.capitalize()} {resource}" in message
    for key in ("reason_code", "field", "action", "detail", "stage"):
        assert result[key] in message
    assert str(checkout) not in message + json.dumps(result)
    if reason == "FILE_MODE":
        assert result["current_mode"] == "0644" and result["required_mode"] == "0600"
        assert "file only" in result["action"] and "directory at 0700" in result["action"]
    else:
        assert "chmod" not in result["action"]
    return result


@pytest.mark.parametrize("name", STATE_NAMES)
def test_state_file_modes(checkout, name):
    state = jobs.settings()["state"]
    target = state / name
    target.touch()
    target.chmod(0o644)
    with pytest.raises(pilot.PrivateFileError) as caught:
        jobs.settings()
    assert caught.value.state_resource == (name, "file") and caught.value.reason == "FILE_MODE"
    result = state_failure(checkout, name, "FILE_MODE")
    assert result["error"] == "ValueError"
    assert target.stat().st_mode & 0o777 == 0o644
    assert state.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("reason", ["FILE_SYMLINK", "FILE_LINKS", "FILE_TYPE"])
def test_state_object_guards(checkout, reason):
    state = jobs.settings()["state"]
    target = state / "operation.lock"
    if reason == "FILE_SYMLINK":
        target.symlink_to(checkout / SECRET)
    elif reason == "FILE_LINKS":
        target.touch()
        (checkout / SECRET).hardlink_to(target)
    else:
        target.mkdir()
    with pytest.raises(pilot.PrivateFileError) as caught:
        jobs.settings()
    assert caught.value.reason == reason
    state_failure(checkout, target.name, reason)


@pytest.mark.parametrize("directory", [True, False])
def test_state_owner(checkout, monkeypatch, directory):
    state = jobs.settings()["state"]
    target = state if directory else state / "server.lock"
    if not directory:
        target.touch()
    original = Path.stat

    def foreign(path, **kwargs):
        info = original(path, **kwargs)
        if path == target:
            return os.stat_result((*info[:4], info.st_uid + 1, *info[5:]))
        return info

    monkeypatch.setattr(Path, "stat", foreign)
    with pytest.raises(ValueError) as caught:
        jobs.settings()
    result = jobs.diagnostic(caught.value)
    assert result["reason_code"] == ("STATE_OWNER" if directory else "FILE_OWNER")
    assert result["resource"] == ("state" if directory else "server.lock")
    assert result["resource_type"] == ("directory" if directory else "file")
    assert "chmod" not in result["action"] and "required_mode" not in result


@pytest.mark.parametrize("name", ["state", "maintenance"])
def test_directory_mode_is_not_a_file_mode(checkout, name):
    cfg = jobs.settings()
    folder = cfg["state" if name == "state" else "folder"]
    (folder / "operation.lock").touch(mode=0o600)
    folder.chmod(0o755)
    result = state_failure(checkout, name, "STATE_PERMISSIONS", "directory")
    assert result["current_mode"] == "0755" and result["required_mode"] == "0700"
    assert "0600" not in result["action"]


def test_multiple_invalid_files_and_valid_state(checkout):
    state = jobs.settings()["state"]
    for name in STATE_NAMES:
        (state / name).touch(mode=0o600)
    pilot.state_directory(state, checkout / "fits")
    assert cli("status", "--json", expected=0)["errors"] == 0
    invalid = {"operation.lock", "index.zip"}
    for name in invalid:
        (state / name).chmod(0o644)
    first = cli("status", "--json")
    assert first["resource"] in invalid and first["reason_code"] == "FILE_MODE"
    (state / first["resource"]).chmod(0o600)
    assert cli("status", "--json")["resource"] in invalid - {first["resource"]}


@pytest.mark.parametrize("name, label", [
    ("server.lock", "server.lock"),
    ("health.json", "health.json"),
    ("update-astronomy.json", "update-astronomy.json"),
    ("refresh.log." + SECRET, "refresh.log (other rotation)"),
])
def test_maintenance_objects(checkout, name, label):
    folder = jobs.settings()["folder"]
    target = folder / name
    target.write_text(SECRET)
    target.chmod(0o644)
    state_failure(checkout, "maintenance/" + label, "FILE_MODE")


def test_history_redaction(checkout):
    cfg = jobs.settings()
    (cfg["folder"] / "backup.json").write_text(SECRET)
    result = state_failure(checkout, "maintenance/backup.json", "INVALID_STATE_RECORD")
    assert result["error"] == "JSONDecodeError"
    path = cfg["folder"] / (SECRET + ".json")
    path.symlink_to(checkout / SECRET)
    with pytest.raises(pilot.PrivateFileError) as caught:
        jobs.read(cfg, SECRET)
    diagnostic = jobs.diagnostic(caught.value)
    assert diagnostic["resource"] == "maintenance/job record"
    assert SECRET not in json.dumps(diagnostic)


def test_state_directory_replaced_by_file(checkout):
    (checkout / "state").touch()
    result = state_failure(checkout, "state", "STATE_TYPE", "directory")
    assert result["error"] == "FileExistsError"
