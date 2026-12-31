"""Operator choices. Only storage jobs resolve paths on backup media."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import tomllib

from . import pilot
from .maintenance_backup import Failure, diagnostic_field, require

CONFIG = Path("configs/maintenance.toml")
STORAGE_PATHS = ("mount", "repository", "password_file", "work")
SWITCHES = {"check-astronomy": "astronomy_check_enabled", "update-astronomy": "astronomy_update_enabled",
            "backup": "backup_enabled", "restore-test": "restore_test_enabled", "health": "health_check_enabled"}
DEFAULTS = dict(min_free_bytes=10 * 1024**3, max_backup_hours=30, daily=14, weekly=8, monthly=12,
                prediction_days=30, polar_lag_days=90)


def options():
    raw = {}
    with diagnostic_field("configs/maintenance.toml"):
        try:
            pilot.private_file(CONFIG)
        except FileNotFoundError:
            pass  # The optional file is absent. All jobs default to disabled.
        else:
            require(CONFIG.absolute().resolve() == CONFIG.absolute(), "INVALID_CONFIG_PATH")
            raw = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    legacy = not raw.keys() & set(SWITCHES.values()) and all(k in raw for k in (*STORAGE_PATHS, "repository_id"))
    cfg = DEFAULTS | dict.fromkeys(SWITCHES.values(), legacy) | raw
    allowed = {*DEFAULTS, *SWITCHES.values(), *STORAGE_PATHS, "backup_directory", "repository_id", "notify", "recipient"}
    require(set(cfg) <= allowed, "UNKNOWN_SETTING")
    for key in SWITCHES.values():
        require(type(cfg[key]) is bool, "INVALID_BOOLEAN", field=key)
    for key in DEFAULTS:
        require(type(cfg[key]) is int and cfg[key] > 0, "INVALID_LIMIT", field=key)
    require(bool(cfg.get("notify")) == bool(cfg.get("recipient")), "NOTIFY_CONFIG")
    if cfg.get("notify"):
        with diagnostic_field("notify"):
            require(Path(cfg["notify"]).is_absolute() and isinstance(cfg["recipient"], str), "NOTIFY_CONFIG")
    return cfg


def uses_storage(cfg):
    return cfg["backup_enabled"] or cfg["restore_test_enabled"]


def enabled(cfg, job):
    return cfg[SWITCHES[job]] if job in SWITCHES else uses_storage(cfg)


def settings():
    cfg = options()
    origins = {}
    values = pilot.configuration(quiet=True, origins=origins)
    require(values["RT4_ARCHIVE_ROOT"], "ARCHIVE_CONFIG")
    field = "RT4_ARCHIVE_ROOT"
    try:
        root = Path(values[field]).expanduser()
        pilot.require_root(root, for_repair=True)
        field = "RT4_ARCHIVE_STATE"
        state = Path(values[field]).expanduser()
        require(not root.is_relative_to(state), "STATE_OVERLAP")
        pilot.state_directory(state, root, location="state")
        folder = pilot.state_directory(state / "maintenance", root, location="maintenance")
    except (Failure, ValueError, OSError, TypeError, RuntimeError) as exc:
        exc.maintenance_field = field
        exc.archive_origin = origins[field]
        raise
    return dict(cfg, state=state, root=root, folder=folder)


def read(cfg, job):
    path = cfg["folder"] / (job + ".json")
    if not os.path.lexists(path):
        return {}
    known = (*SWITCHES, "verify", "retention", "status", "repository", "reload", "mount", "manual-check", "leap-seconds")
    label = job + ".json" if job in known else "job record"
    with pilot.state_resource("maintenance/" + label, "file"):
        pilot.private_file(path)
        return json.loads(path.read_bytes())


def exclusive_file(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def save(cfg, job, record):
    with NamedTemporaryFile(dir=cfg["folder"], delete=False) as out:
        out.write(json.dumps(record, allow_nan=False).encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, cfg["folder"] / (job + ".json"))
    fd = os.open(cfg["folder"], os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record_leaps(state, root, record, info):
    """Keep the manual observation independent of every scheduled job and its configuration."""
    cfg = {"folder": pilot.state_directory(state / "maintenance", root, location="maintenance")}
    if record and info["changed"]:
        save(cfg, "reload", {"birth": record["birth"]})
    save(cfg, "leap-seconds", {"finished": datetime.now(timezone.utc).isoformat(), "expires": info["expires"]})


def separate(path, others):
    for other in others:
        require(not (path.is_relative_to(other) or other.is_relative_to(path)), "PATH_OVERLAP")


def absolute(value, *, field=None):
    with diagnostic_field(field):
        path = Path(value)
        require(path.is_absolute() and path.resolve() == path, "INVALID_PATH", field=field)
    return path


def storage_settings(cfg, *, setup=False):
    pin = read(cfg, "repository")
    directory = cfg.get("backup_directory") or pin.get("backup_directory")
    if directory:
        directory = absolute(directory, field="backup_directory")
        require(directory.is_dir(), "BACKUP_DIRECTORY_MISSING")
        if "repository" not in cfg:
            if pin:
                require(str(directory) == pin.get("backup_directory"), "WRONG_REPOSITORY")
                cfg["repository"] = pin["repository"]
            elif os.path.lexists(directory / "config"):
                cfg["repository"] = directory
            else:
                require(not any(os.path.lexists(directory / k) for k in ("data", "keys", "snapshots", "index")),
                        "INVALID_REPOSITORY")
                cfg["repository"] = directory / "restic"
        if "mount" not in cfg:
            cfg["mount"] = pin.get("mount") or next(p for p in (directory, *directory.parents) if p.is_mount())
            require(Path(cfg["mount"]) != Path("/"), "MOUNT_MISSING")
    cfg.setdefault("password_file", Path.home() / ".config/rt4/restic-password")
    cfg.setdefault("work", cfg["state"].with_name(cfg["state"].name + "-maintenance-work"))
    for key in STORAGE_PATHS:
        require(key in cfg, "SETUP_REQUIRED", field=key)
        cfg[key] = absolute(cfg[key], field=key)
    if pin:
        require(str(cfg["repository"]) == pin["repository"] and str(cfg["mount"]) == pin["mount"]
                and cfg.get("repository_id", pin["repository_id"]) == pin["repository_id"], "WRONG_REPOSITORY")
        cfg["repository_id"] = pin["repository_id"]
    if not setup or "repository_id" in cfg:
        with diagnostic_field("repository_id"):
            require(re.fullmatch("[0-9a-f]{64}", cfg.get("repository_id", "")), "REPOSITORY_ID")
    locations = [cfg[k] for k in ("root", "state", "repository", "work", "password_file")]
    for i, path in enumerate(locations):
        separate(path, locations[:i])
    require(cfg["repository"].is_relative_to(cfg["mount"]) and cfg["repository"] != cfg["mount"], "TARGET_PATH")
    separate(cfg["password_file"], [cfg["mount"]])
    config, _ = pilot.configuration_file()
    registry = Path(os.environ.get("RT4_ARCHIVE_TRANSITIONS_FILE", "configs/transitions.yaml"))
    require(cfg["password_file"] not in (config, Path.cwd() / "uv.lock", CONFIG.absolute(), registry.absolute()),
            "PASSWORD_IN_BACKUP")
    require(not any((p / ".git").is_file() or (p / ".git/HEAD").is_file() for p in cfg["password_file"].parents),
            "PASSWORD_IN_CHECKOUT")
    pilot.state_directory(cfg["work"], cfg["root"], create=setup)


def startup_hint():
    """Never make pilot startup depend on a working mount or scheduler."""
    try:
        cfg = options()
        if not uses_storage(cfg):
            return
        state = Path(pilot.configuration(quiet=True)["RT4_ARCHIVE_STATE"]).expanduser()
        password = Path(cfg.get("password_file", Path.home() / ".config/rt4/restic-password"))
        pilot.private_file(password)
        if (state / "maintenance/repository.json").is_file() or (
                cfg.get("repository_id") and all(cfg.get(k) for k in STORAGE_PATHS)):
            return
    except Exception:
        pass
    print("Maintenance configuration incomplete. Run ./start_archive.sh maintenance setup.", file=sys.stderr)
