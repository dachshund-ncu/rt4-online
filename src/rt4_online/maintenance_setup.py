"""Interactive provisioning. No repository initialization from scheduled jobs."""

import getpass
import json
import os
from pathlib import Path
import re
import sys
import warnings

from . import maintenance_backup as storage, pilot
from .maintenance_backup import require
from .maintenance_config import CONFIG, SWITCHES, exclusive_file, read, save, storage_settings, uses_storage


def confirm(question, default=False):
    answer = input(question + (" [Y/n] " if default else " [y/N] ")).strip().lower()
    return default if not answer else answer in ("y", "yes")


def prompt_password(new):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = getpass.getpass("Enter backup password: ")
        require(value.strip() and value == value.strip() and not any(c in value for c in "\r\n\0"), "INVALID_PASSWORD")
        if new:
            require(getpass.getpass("Confirm backup password: ") == value, "PASSWORD_MISMATCH")
        return value.encode()


def provision(cfg):
    storage_settings(cfg, setup=True)
    storage.restic_binary()
    storage.check_mount(cfg)
    repo, password = cfg["repository"], cfg["password_file"]
    print(f"Mounted volume {cfg['mount']}\nRepository {repo}")
    known = cfg.get("repository_id")
    exists = os.path.lexists(repo)
    require(not known or exists, "KNOWN_REPOSITORY_MISSING")
    if exists:
        require(repo.is_dir() and os.access(repo, os.R_OK | os.W_OK | os.X_OK), "TARGET_ACCESS")
    new = not exists or not any(repo.iterdir())
    if new:
        require(cfg["backup_enabled"] and not known and not read(cfg, "backup").get("last_snapshot")
                and not read(cfg, "restore-test").get("tested"), "KNOWN_REPOSITORY_MISSING")
        require(os.access(repo.parent, os.W_OK | os.X_OK), "TARGET_ACCESS")
        require(confirm("Confirm this mounted volume and initialize an empty encrypted repository?"), "CANCELLED")
    else:
        require((repo / "config").is_file() and not (repo / "config").is_symlink(), "INVALID_REPOSITORY")
    secret = None
    if not os.path.lexists(password):
        pilot.state_directory(password.parent, cfg["root"])
        secret = prompt_password(new)
    with storage.pinned_repository(cfg, create=not exists, secret=secret) as (restic, target):
        if new:
            require(not any(target.iterdir()), "TARGET_NOT_EMPTY")
            storage.space(target, cfg)
            restic("init")
        identity = json.loads(restic("cat", "config"))["id"]
        require(re.fullmatch("[a-f0-9]{64}", identity) and (not known or known == identity), "WRONG_REPOSITORY")
        restic("snapshots", json_output=True)
        if secret is not None:
            exclusive_file(password, secret + b"\n")
            print("Password saved. Keep an independent recovery copy of the password off this host.")
        if new and secret is None:
            print("Keep an independent recovery copy of the password off this host.")
    pin = dict(repository_id=identity, repository=str(repo), mount=str(cfg["mount"]))
    if cfg.get("backup_directory"):
        pin["backup_directory"] = str(cfg["backup_directory"])
    existing = read(cfg, "repository")
    if not existing:
        save(cfg, "repository", pin)
    print("Repository identity verified and saved.")


def setup(cfg):
    from .maintenance_schedule import availability

    require(sys.stdin.isatty(), "TTY_REQUIRED")
    pilot.require_root(cfg["root"])
    require(pilot.configuration_file()[0], "ARCHIVE_CONFIG")
    print("RT4 Observatory Maintenance Setup")
    print(f"Archive root {cfg['root']}\nPrivate state {cfg['state']}")
    if not CONFIG.exists():
        require(confirm("Create configs/maintenance.toml?"), "CANCELLED")
        for job, key in SWITCHES.items():
            cfg[key] = confirm(f"Enable {job}?", job not in ("backup", "restore-test"))
        lines = [f"{k} = {str(cfg[k]).lower()}" for k in SWITCHES.values()]
        if uses_storage(cfg):
            cfg["backup_directory"] = input("Existing backup directory (absolute path): ").strip()
            require(Path(cfg["backup_directory"]).is_absolute(), "INVALID_PATH")
            lines.append("backup_directory = " + json.dumps(cfg["backup_directory"]))
        require(CONFIG.parent.absolute().resolve() == CONFIG.parent.absolute(), "INVALID_CONFIG_PATH")
        CONFIG.parent.mkdir(mode=0o700, exist_ok=True)
        exclusive_file(CONFIG, ("\n".join(lines) + "\n").encode())
    else:
        print("Using existing configs/maintenance.toml. Edit switches there to change jobs.")
    for name, key in SWITCHES.items():
        print(f"{name:20} {'ENABLED' if cfg[key] else 'DISABLED'}")
    print(availability()["diagnostic"])
    if cfg["astronomy_check_enabled"] or cfg["astronomy_update_enabled"]:
        print("Check the pilot cache with ./start_archive.sh maintenance check-astronomy.")
    if cfg["backup_enabled"] and not (cfg["state"] / "index.zip").is_file():
        print("Before backup, run ./start_archive.sh refresh.")
    if uses_storage(cfg):
        database, _ = storage.database_source(cfg)
        if database:
            from .archive_db import inspect
            status = inspect(database, verify=True)
            print(f"SQLite archive schema {status['schema_version']} ({status['status']}), online backup enabled.")
        with pilot.lock(cfg["folder"] / "storage.lock"):
            if not (cfg.get("repository") or cfg.get("backup_directory") or read(cfg, "repository")):
                cfg["backup_directory"] = input("Existing backup directory (absolute path): ").strip()
            provision(cfg)
    print("Setup complete. Use maintenance install and enable for automatic runs.")
