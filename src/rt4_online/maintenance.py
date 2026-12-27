"""One-shot jobs for the Linux pilot. Scheduling and retries belong to systemd."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic
import tomllib

from . import maintenance_backup as storage, pilot
from .maintenance_backup import Failure, require

STORAGE_PATHS = ("mount", "repository", "password_file", "work")
DEFAULTS = dict(min_free_bytes=10 * 1024**3, max_backup_hours=30, daily=14, weekly=8, monthly=12,
                prediction_days=30, polar_lag_days=90)
DEADLINES = {"check-astronomy": 30, "update-astronomy": 8 * 24, "restore-test": 35 * 24,
             "backup": 30, "health": 30}
JOBS = (*DEADLINES, "verify", "retention", "status", "schedule")
HISTORY_FIELDS = ("history_status", "history_transactions", "history_products", "history_seconds", "history_error")
BACKUP_FIELDS = (*HISTORY_FIELDS, "last_snapshot", "last_degraded_snapshot", "technical_status")
DEGRADED_EXIT = 65  # RestartPreventExitStatus in the maintenance service.


def now():
    return datetime.now(timezone.utc)


def settings():
    path = Path("configs/maintenance.toml")
    pilot.private_file(path)
    cfg = DEFAULTS | tomllib.loads(path.read_text())
    require(set(cfg) <= {*DEFAULTS, *STORAGE_PATHS, "repository_id", "notify", "recipient"}, "UNKNOWN_SETTING")
    for key in DEFAULTS:
        require(type(cfg[key]) is int and cfg[key] > 0, "INVALID_LIMIT")
    require(bool(cfg.get("notify")) == bool(cfg.get("recipient")), "NOTIFY_CONFIG")
    if cfg.get("notify"):
        require(Path(cfg["notify"]).is_absolute() and isinstance(cfg["recipient"], str), "NOTIFY_CONFIG")
    values = pilot.configuration(quiet=True)
    root = Path(values["RT4_ARCHIVE_ROOT"]).expanduser()
    state = Path(values["RT4_ARCHIVE_STATE"]).expanduser()
    pilot.require_root(root, for_repair=True)
    pilot.state_directory(state, root, create=False)
    require(not root.is_relative_to(state), "STATE_OVERLAP")
    folder = state / "maintenance"
    pilot.state_directory(folder, root)
    return dict(cfg, state=state, root=root, folder=folder)


def storage_settings(cfg):
    # Never touch the backup mount on an astronomy job.
    for key in STORAGE_PATHS:
        path = Path(cfg[key])
        require(path.is_absolute() and path.resolve() == path, "INVALID_PATH")
        cfg[key] = path
    require(re.fullmatch("[0-9a-f]{64}", cfg["repository_id"]), "REPOSITORY_ID")
    locations = [cfg[k] for k in ("root", "state", "repository", "work", "password_file")]
    for i, path in enumerate(locations):
        for other in locations[:i]:
            require(not (path.is_relative_to(other) or other.is_relative_to(path)), "PATH_OVERLAP")
    pilot.state_directory(cfg["work"], cfg["root"], create=False)


def read(cfg, job):
    path = cfg["folder"] / (job + ".json")
    if not path.exists():
        return {}
    pilot.private_file(path)
    return json.loads(path.read_bytes())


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


def assess(cfg, info):
    today = now()
    mjd = today.timestamp() / 86400 + 40587
    age = mjd - info["predictive_start"]
    limit = cfg["prediction_days"]
    if info["max_age"] is not None:
        limit = min(limit, info["max_age"])
    info.update(age_days=round(age, 2), limit_days=limit)
    warnings = []
    if age > limit:
        warnings.append("STALE_PREDICTIONS")
        info["resources"]["IERS A"] = "WARNING"
    if not info["ut1_mjd"][0] <= mjd <= info["ut1_mjd"][1]:
        warnings.append("UT1_COVERAGE")
        info["resources"]["IERS A"] = "ERROR"
    if mjd < info["polar_motion_mjd"][0] or mjd - info["polar_motion_mjd"][1] > cfg["polar_lag_days"]:
        warnings.append("POLAR_COVERAGE")
        info["resources"]["IERS B"] = "WARNING"
    if today.replace(tzinfo=None) >= datetime.fromisoformat(info["expires"]):
        warnings.append("LEAPS_EXPIRED")
        info["resources"]["leap seconds"] = "ERROR"
    return warnings


def astronomy(cfg, update, report):
    state = cfg["state"]
    with pilot.lock(state / "operation.lock"), TemporaryDirectory(dir=state) as temp:
        record = pilot.running(state)
        require(not record or record["root"] == str(cfg["root"]), "PILOT_MISMATCH")
        result = Path(temp) / "result"
        ok = pilot.astronomy(record, repair_root=cfg["root"] if update else None,
                             state=state, update_tables=update, result=result)
        if result.exists():
            report.update(json.loads(result.read_bytes()))
        if update and not ok:
            # Even a failed download deserves an independent offline check of the survivor.
            check = Path(temp) / "offline"
            report["offline_ok"] = pilot.astronomy(record, result=check)
            if check.exists():
                report.update(json.loads(check.read_bytes()))
                if report["offline_ok"]:
                    report["warnings"] = assess(cfg, report)
        require(ok, "IERS_UPDATE_FAILED" if update else "OFFLINE_INIT_FAILED")
        report["warnings"] = assess(cfg, report)
        if update:
            report["unchanged"] = not report["changed"]
            if report["changed"] and record:
                save(cfg, "reload", {"birth": record["birth"]})
        if record and read(cfg, "reload").get("birth") == record["birth"]:
            report["warnings"].append("RELOAD_REQUIRED")
        require("ERROR" not in report["resources"].values(), "ASTRONOMY_INVALID")


def age(timestamp):
    return (now() - datetime.fromisoformat(timestamp)).total_seconds() / 3600


def health(cfg, report):
    warnings = report["warnings"]
    jobs = {name: read(cfg, name) for name in (*DEADLINES, "verify")}
    report["jobs"] = {name: item.get("status", "NEVER") for name, item in jobs.items()}
    for name, hours in DEADLINES.items():
        last = jobs[name].get("success")
        if name == "backup":
            hours = cfg["max_backup_hours"]
        if not last or not 0 <= age(last) <= hours:
            warnings.append("MISSED_" + name.upper().replace("-", "_"))
    for name, item in jobs.items():
        if item.get("status") == "ERROR" and name != "health":
            warnings.append("FAILED_" + name.upper().replace("-", "_"))
    astro = max((jobs[j] for j in ("check-astronomy", "update-astronomy")),
                key=lambda j: j.get("finished", ""))
    report["resources"] = astro.get("resources", {})
    warnings.extend(astro.get("warnings", []))
    record = pilot.running(cfg["state"])
    if record and read(cfg, "reload").get("birth") == record["birth"]:
        report["reload"] = "RELOAD_REQUIRED"
        if "RELOAD_REQUIRED" not in warnings:
            warnings.append("RELOAD_REQUIRED")
    else:
        report["reload"] = "NOT_REQUIRED"
        if "RELOAD_REQUIRED" in warnings:
            warnings.remove("RELOAD_REQUIRED")
    backup = jobs["backup"]
    report.update({key: backup[key] for key in BACKUP_FIELDS if key in backup})
    if backup.get("history_status") in ("INCOMPLETE", "CORRUPT", "UNSAFE"):
        warnings.append("HISTORY_REVIEW_REQUIRED")
    last = backup.get("point_utc")
    if last:
        report["backup_age_hours"] = round(age(last), 2)
    if not last or not 0 <= age(last) <= cfg["max_backup_hours"]:
        warnings.append("BACKUP_TOO_OLD")
    report["last_restore"] = jobs["restore-test"].get("tested")
    storage_settings(cfg)
    for name in ("root", "state", "work"):
        report[name] = storage.usage(cfg[name], cfg["min_free_bytes"])
    with storage.repository(cfg) as (restic, target):
        report["target"] = storage.usage(target, cfg["min_free_bytes"])
        if any(report[k]["low"] for k in ("root", "state", "work", "target")):
            raise Failure("LOW_SPACE")
        latest = storage.select_snapshot(restic, None)
        report["snapshot"] = latest["id"]
        require(latest["id"] == jobs["backup"].get("last_snapshot"), "BACKUP_STATE_MISMATCH")


def perform(cfg, job, report, selected):
    if job in ("check-astronomy", "update-astronomy"):
        astronomy(cfg, job == "update-astronomy", report)
    elif job in ("status", "health"):
        health(cfg, report)
    else:
        storage_settings(cfg)
        with storage.repository(cfg) as (restic, target):
            if job == "backup":
                storage.backup(cfg, restic, target, report)
                if "history_error" in report:
                    outcome = "Reused" if report["reused"] else "Created"
                    report["action"] = (
                        f"{outcome} rt4-degraded rescue snapshot. Preserve history, inspect transactions "
                        "offline and repeat backup and restore-test after reconciliation. "
                        + ("Use last_snapshot for recovery." if report.get("last_snapshot")
                           else "No checked snapshot recorded locally.")
                    )
                    raise Failure("HISTORY_REVIEW_REQUIRED")
            elif job == "retention":
                report.update(storage.retention(cfg, restic, read(cfg, "restore-test").get("tested")))
            else:
                report["snapshot"] = storage.select_snapshot(restic, selected)["id"]
                if job == "verify":
                    restic("check", "--read-data")
                else:
                    report.update(storage.restore(cfg, restic, target, report["snapshot"]))
                    report["tested"] = report["snapshot"]


def notify(cfg, report):
    if not cfg.get("notify"):
        return "JOURNAL_ONLY"
    fields = ("job", "status", "finished", "warnings", "error", "action", *BACKUP_FIELDS)
    payload = {key: report[key] for key in fields if key in report}
    payload["recipient"] = cfg["recipient"]
    try:
        subprocess.run([cfg["notify"]], input=json.dumps(payload).encode(), timeout=20, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"})
        return "SENT"
    except (OSError, subprocess.SubprocessError):
        return "FAILED"


def error_code(exc):
    if isinstance(exc, Failure):
        return str(exc)
    if isinstance(exc, BlockingIOError) or isinstance(exc.__context__, BlockingIOError):
        return "BUSY"
    if isinstance(exc, PermissionError):
        return "PERMISSION_DENIED"
    if isinstance(exc, FileNotFoundError):
        return "MISSING_PATH"
    return type(exc).__name__


def run(cfg, job, selected=None):
    started = monotonic()
    report = dict(job=job, started=now().isoformat(), warnings=[], errors=0)
    group = "storage" if job in ("backup", "restore-test", "verify", "retention") else job
    try:
        with pilot.lock(cfg["folder"] / (group + ".lock")):
            prior = read(cfg, job)
            for key in ("success", "tested", "last_snapshot", "last_degraded_snapshot", "point_utc"):
                if key == "point_utc" and job != "backup":
                    continue
                if key in prior:
                    report[key] = prior[key]
            if job != "status":
                saved = {k: prior[k] for k in HISTORY_FIELDS if job == "backup" and k in prior}
                save(cfg, job, dict(report, **saved, status="RUNNING"))
            try:
                perform(cfg, job, report, selected)
                report["status"] = "WARNING" if report["warnings"] else (
                    "UNCHANGED" if report.get("unchanged") else "OK")
                report["success"] = now().isoformat()
            except Exception as exc:
                report.update(error=error_code(exc), errors=1, status="ERROR")
                if job == "backup":
                    report.setdefault("technical_status", "FAILED")
                    if report["error"] in ("HISTORY_PATH", "HISTORY_ID", "UNSAFE_ENTRY"):
                        report.update(history_status="UNSAFE", technical_status="ABORTED")
                    elif "history_status" not in report:
                        report.update({k: prior[k] for k in HISTORY_FIELDS if k in prior})
            report.update(seconds=round(monotonic() - started, 3), finished=now().isoformat())
            if "RELOAD_REQUIRED" in report["warnings"]:
                report["action"] = "Save sessions, wait for reductions, then schedule ./start_archive.sh restart"
            if job != "status":
                if report["warnings"] or report["errors"]:
                    report["notification"] = notify(cfg, report)
                save(cfg, job, report)
    except Exception as exc:
        report.update(error=error_code(exc), errors=1, status="ERROR", finished=now().isoformat())
        if job != "status":
            report["notification"] = notify(cfg, report)
    return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="./start_archive.sh maintenance")
    parser.add_argument("job", choices=JOBS)
    parser.add_argument("--snapshot", help="Full checked ID for restore-test (default latest)")
    args = parser.parse_args()
    if args.snapshot and args.job != "restore-test":
        parser.error("--snapshot requires restore-test")
    if args.job == "schedule":
        for path in sorted(Path("deploy/systemd").glob("*.timer")):
            print(path.stem, *[line for line in path.read_text().splitlines() if line.startswith("OnCalendar=")])
        return 0
    try:
        report = run(settings(), args.job, args.snapshot)
    except Exception as exc:
        report = dict(job=args.job, status="ERROR", errors=1, error=error_code(exc))
    print(json.dumps(report, sort_keys=True, indent=2 if args.job == "status" else None))
    if report.get("error") == "HISTORY_REVIEW_REQUIRED" and report.get("notification") != "FAILED":
        return DEGRADED_EXIT
    return int(bool(report["errors"]) or report.get("notification") == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
