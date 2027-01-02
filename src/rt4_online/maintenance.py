"""One-shot jobs for the Linux pilot. Scheduling and retries belong to systemd."""

import argparse
from contextlib import nullcontext, redirect_stdout
from datetime import datetime, timezone
import json
import os
import re
import tomllib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from . import maintenance_backup as storage, pilot
from .archive_schema import DatabaseError
from .maintenance_backup import Failure, require
from .maintenance_config import DEFAULTS as DEFAULTS
from .maintenance_config import enabled, options, read, save, settings, storage_settings, uses_storage

DEADLINES = {"check-astronomy": 30, "update-astronomy": 8 * 24, "restore-test": 35 * 24,
             "backup": 30, "health": 30}
JOBS = (*DEADLINES, "verify", "retention", "status", "schedule")
HISTORY_FIELDS = ("history_status", "history_transactions", "history_products", "history_seconds", "history_error")
BACKUP_FIELDS = (*HISTORY_FIELDS, "last_snapshot", "last_degraded_snapshot", "technical_status")
DEGRADED_EXIT = 65  # RestartPreventExitStatus in the maintenance service.


def now():
    return datetime.now(timezone.utc)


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
    # Updates hold the operation lock through publication of the final job record.
    with (nullcontext() if update else pilot.lock(state / "operation.lock")), TemporaryDirectory(dir=state) as temp:
        record = pilot.running(state)
        manual = report.get("source") == "manual"
        root = Path(record["root"]) if manual and record else cfg["root"]
        if manual:
            pilot.require_root(root, for_repair=True)
        require(not record or record["root"] == str(root), "PILOT_MISMATCH")
        result = Path(temp) / "result"
        ok = pilot.astronomy(record, repair_root=root if update else None,
                             state=state, update_tables=update, result=result, verbose=manual)
        if result.exists():
            report.update(json.loads(result.read_bytes()))
        if update and not ok:
            # Even a failed download deserves an independent offline check of the survivor.
            check = Path(temp) / "offline"
            report["offline_ok"] = pilot.astronomy(record, result=check)
            if check.exists():
                survivor = json.loads(check.read_bytes())
                if "failure_reason" in survivor:
                    report["offline_failure"] = survivor.pop("failure_reason")
                report.update(survivor)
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
        # A readable, expired leap table is a separate health problem. Only
        # the A/B job can succeed with this error, after offline verification.
        require(all(status != "ERROR" or (update and name == "leap seconds"
                                         and "LEAPS_EXPIRED" in report["warnings"])
                    for name, status in report["resources"].items()), "ASTRONOMY_INVALID")


def age(timestamp):
    return (now() - datetime.fromisoformat(timestamp)).total_seconds() / 3600


def health(cfg, report):
    warnings = report["warnings"]
    jobs = {name: read(cfg, name) for name in (*DEADLINES, "verify")}
    report["jobs"] = {name: item.get("status", "NEVER") for name, item in jobs.items()}
    for name in jobs:
        if not enabled(cfg, name):
            report["jobs"][name] = "DISABLED"
    for name, hours in DEADLINES.items():
        if not enabled(cfg, name):
            continue
        last = jobs[name].get("success")
        if name == "backup":
            hours = cfg["max_backup_hours"]
        if not last or not 0 <= age(last) <= hours:
            warnings.append("MISSED_" + name.upper().replace("-", "_"))
    for name, item in jobs.items():
        if enabled(cfg, name) and item.get("status") == "ERROR" and name != "health":
            warnings.append("FAILED_" + name.upper().replace("-", "_"))
    update = jobs["update-astronomy"]
    if update:
        report["iers_update"] = {key: update[key] for key in
            ("source", "started", "finished", "status", "success", "changed", "error", "failure_reason")
            if key in update}
        if update.get("source") == "manual" and update.get("status") == "ERROR" and not enabled(cfg, "update-astronomy"):
            warnings.append("FAILED_MANUAL_IERS_UPDATE")
    astro = max((jobs[j] for j in ("check-astronomy", "update-astronomy")
                 if enabled(cfg, j) or jobs[j].get("source") == "manual"), default={},
                key=lambda j: j.get("finished", ""))
    report["resources"] = astro.get("resources", {}).copy()
    warnings.extend(astro.get("warnings", []))
    if astro or enabled(cfg, "check-astronomy") or enabled(cfg, "update-astronomy"):
        manual = read(cfg, "leap-seconds")
        expires = astro.get("expires")
        if manual and manual["finished"] > astro.get("finished", ""):
            expires = manual["expires"]
            report["resources"]["leap seconds"] = "OK"
            if "LEAPS_EXPIRED" in warnings:
                warnings.remove("LEAPS_EXPIRED")
        if expires:
            report["expires"] = expires
            if now().replace(tzinfo=None) >= datetime.fromisoformat(expires):
                report["resources"]["leap seconds"] = "ERROR"
                if "LEAPS_EXPIRED" not in warnings:
                    warnings.append("LEAPS_EXPIRED")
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
    if (cfg["backup_enabled"] and report["job"] == "status"
            and "UNPROTECTED_CHANGES" in jobs["health"].get("warnings", [])
            and jobs["health"].get("finished", "") > backup.get("success", "")):
        warnings.append("UNPROTECTED_CHANGES")
    if cfg["backup_enabled"] and backup.get("history_status") in ("INCOMPLETE", "CORRUPT", "UNSAFE"):
        warnings.append("HISTORY_REVIEW_REQUIRED")
    created = backup.get("snapshot_utc", backup.get("point_utc"))
    covered = backup.get("coverage_utc", backup.get("point_utc"))
    if created:
        report["backup_age_hours"] = round(age(created), 2)
    if covered:
        report["coverage_age_hours"] = round(age(covered), 2)
    if cfg["backup_enabled"] and (not covered or not 0 <= age(covered) <= cfg["max_backup_hours"]):
        warnings.append("BACKUP_TOO_OLD")
    checks = [jobs[name].get("verified_utc") for name in ("backup", "restore-test", "verify")]
    if uses_storage(cfg):
        checks.append(read(cfg, "manual-check").get("verified_utc"))
    report.update(snapshot_utc=created, coverage_utc=covered, last_restore=jobs["restore-test"].get("tested"),
                  restore_utc=jobs["restore-test"].get("success"),
                  verified_utc=max(filter(None, checks), default=None))
    for name in ("root", "state"):
        report[name] = storage.usage(cfg[name], cfg["min_free_bytes"])
    if not uses_storage(cfg):
        require(not (report["root"]["low"] or report["state"]["low"]), "LOW_SPACE")
        return
    storage_settings(cfg)
    report["work"] = storage.usage(cfg["work"], cfg["min_free_bytes"])
    with storage.repository(cfg) as (restic, target):
        report["target"] = storage.usage(target, cfg["min_free_bytes"])
        if any(report[k]["low"] for k in ("root", "state", "work", "target")):
            raise Failure("LOW_SPACE")
        latest = storage.select_snapshot(restic, None)
        report["snapshot"] = latest["id"]
        if cfg["backup_enabled"]:
            require(latest["id"] == backup.get("last_snapshot"), "BACKUP_STATE_MISMATCH")
            if report["job"] == "health" and not storage.source_matches(cfg, restic, latest):
                warnings.append("UNPROTECTED_CHANGES")
                report["action"] = "Refresh the index, run maintenance backup and check health again."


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
                    storage.verify_repository(restic, report)
                else:
                    report.update(storage.restore(cfg, restic, target, report["snapshot"], report))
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
    if isinstance(exc, pilot.PrivateFileError):
        return "ValueError"
    if isinstance(exc, (Failure, DatabaseError)):
        return str(exc)
    if isinstance(exc, BlockingIOError) or isinstance(exc.__context__, BlockingIOError):
        return "BUSY"
    if isinstance(exc, PermissionError):
        return "PERMISSION_DENIED"
    if isinstance(exc, FileNotFoundError):
        return "MISSING_PATH"
    return type(exc).__name__


def diagnostic(exc):
    """Build safe fields for CLI, journal and saved failures from the same cause."""
    code = "CANCELLED" if isinstance(exc, (KeyboardInterrupt, EOFError)) else error_code(exc)
    field = getattr(exc, "maintenance_field", None)
    resource = getattr(exc, "state_resource", None)
    reason = code
    if isinstance(exc, pilot.PrivateFileError):
        reason = exc.reason
    elif resource and isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        reason = "INVALID_STATE_RECORD"
    elif resource and isinstance(exc, FileExistsError) and resource[1] == "directory":
        reason = "STATE_TYPE"
    elif isinstance(exc, tomllib.TOMLDecodeError):
        reason = "TOML_SYNTAX"
    elif isinstance(exc, UnicodeDecodeError) and field:
        reason = "CONFIG_ENCODING"
    elif hasattr(exc, "archive_reason"):
        reason = exc.archive_reason
    elif code in ("TypeError", "ValueError", "RuntimeError") and field:
        reason = {"notify": "NOTIFY_CONFIG", "repository_id": "REPOSITORY_ID"}.get(field, "INVALID_PATH")

    data = dict(error=code, reason_code=reason)
    if hasattr(exc, "archive_origin"):
        data["source"], line = exc.archive_origin
        if line is not None:
            data["line"] = line
    if resource:
        data.update(stage="file access", field=field or "RT4_ARCHIVE_STATE",
                    resource=resource[0], resource_type=resource[1])
    elif reason in ("TOML_SYNTAX", "CONFIG_ENCODING", "INVALID_LIMIT", "INVALID_BOOLEAN",
                    "UNKNOWN_SETTING", "NOTIFY_CONFIG", "INVALID_CONFIG_PATH"):
        data.update(stage="configuration", field=field or "configs/maintenance.toml")
    elif reason == "BUSY":
        data.update(stage="lock")
    elif reason.startswith("SYSTEMD_"):
        data.update(stage="scheduler", field="systemctl --user")
    elif reason == "RESTIC_MISSING":
        data.update(stage="dependency", field="restic")
    elif field or reason in ("ARCHIVE_CONFIG", "REPOSITORY_ID", "SETUP_REQUIRED"):
        data.update(stage="configuration", field=field or (
            "RT4_ARCHIVE_ROOT" if reason == "ARCHIVE_CONFIG" else "repository_id"))
    elif isinstance(exc, (pilot.PrivateFileError, OSError)):
        data.update(stage="file access")
    else:
        data.update(stage="operation")

    if reason == "TOML_SYNTAX":
        # Python 3.13 only exposes coordinates in the parser-generated suffix.
        # Extract digits alone, never the message or the input document.
        if hasattr(exc, "lineno") and hasattr(exc, "colno"):
            data.update(line=exc.lineno, column=exc.colno)
        elif match := re.search(r"\(at line ([0-9]+), column ([0-9]+)\)\Z", exc.args[0]):
            data.update(line=int(match[1]), column=int(match[2]))
    if reason == "FILE_MODE":
        data.update(current_mode=f"{exc.mode:04o}", required_mode="0600")
    elif reason == "STATE_PERMISSIONS":
        data.update(current_mode=f"{exc.mode:04o}", required_mode="0700")
    if reason in DETAILS:
        data["detail"] = DETAILS[reason]
        data["action"] = action(reason, resource=data.get("resource"))
    return data


DETAILS = {
    "FILE_MODE": "Group or other permission bits are set.",
    "FILE_OWNER": "The file owner differs from the pilot user.",
    "FILE_TYPE": "Expected a regular file.",
    "FILE_SYMLINK": "A symbolic link is not allowed.",
    "FILE_LINKS": "The file has more than one hard link.",
    "CONFIG_ENCODING": "Configuration must use UTF-8.",
    "TOML_SYNTAX": "Invalid TOML syntax.",
    "UNKNOWN_SETTING": "Unrecognized maintenance setting.",
    "INVALID_BOOLEAN": "Expected a TOML boolean.",
    "INVALID_LIMIT": "Expected a positive integer.",
    "NOTIFY_CONFIG": "Notification settings are incomplete or invalid.",
    "INVALID_CONFIG_PATH": "The configuration directory resolves through a link.",
    "INVALID_PATH": "Expected an absolute path without links or traversal.",
    "PATH_OVERLAP": "Storage, archive, state or password locations overlap.",
    "MOUNT_MISSING": "The required backup volume is not mounted at the configured location.",
    "ARCHIVE_CONFIG": "Archive root is not configured.",
    "INVALID_REFRESH_INTERVAL": "Expected a nonnegative integer.",
    "INVALID_UPLOAD_LIMIT": "Expected an integer from 1 through 10000 (at most five digits).",
    "ARCHIVE_SYNTAX": "Expected KEY=value.",
    "ARCHIVE_LITERAL": "Expected a literal setting without command substitution or NUL.",
    "ARCHIVE_UNKNOWN_KEY": "Unrecognized archive setting.",
    "ARCHIVE_EMPTY": "The archive setting is empty.",
    "ARCHIVE_READ": "Cannot read the archive configuration.",
    "ARCHIVE_FILE_TYPE": "Expected a regular archive configuration file.",
    "ARCHIVE_TARGET": "Broken configuration link or missing target.",
    "STATE_OVERLAP": "The archive and state directories overlap.",
    "STATE_PERMISSIONS": "Group or other permission bits are set on the directory.",
    "STATE_OWNER": "The directory owner differs from the pilot user.",
    "STATE_TYPE": "Expected a state directory.",
    "INVALID_STATE_RECORD": "Cannot decode the maintenance JSON record.",
    "SETUP_REQUIRED": "An active storage job needs a missing setting.",
    "REPOSITORY_ID": "The repository identity is missing or invalid.",
    "BACKUP_DIRECTORY_MISSING": "The configured backup directory is unavailable.",
    "MISSING_PATH": "A required file or directory is missing.",
    "PERMISSION_DENIED": "Access was denied.",
    "BUSY": "Another operation holds the required lock.",
    "RESTIC_MISSING": "The active storage task requires Restic.",
    "SYSTEMD_USER_UNAVAILABLE": "The systemd user manager is unavailable.",
    "SYSTEMD_USER_FAILED": "A systemd user command failed.",
}


def show_failure(report):
    print(f"Maintenance {report['job']} failed during {report['stage']} ({report['reason_code']}).")
    if report.get("field"):
        print("Check", report["field"])
    if report.get("resource"):
        print(report["resource_type"].capitalize(), report["resource"])
    if report.get("source"):
        print("Source", report["source"])
    if report.get("line"):
        column = f", column {report['column']}" if "column" in report else ""
        print(f"Line {report['line']}{column}.")
    if report.get("detail"):
        print(report["detail"])
    if report.get("current_mode"):
        print(f"Current mode {report['current_mode']}. Required mode {report['required_mode']}.")
    print(report["action"])
    if report.get("effect"):
        print(report["effect"])


def manual_update(root, state):
    """Use the same A/B record even without a maintenance configuration or timer."""
    # Bypass only the job switch. Read the same limits and notification policy
    # without resolving backup storage or changing the pilot's selected paths.
    try:
        cfg = options()
    except (Failure, TypeError, ValueError, OSError) as exc:
        info = diagnostic(exc)
        raise ValueError(f"Invalid configs/maintenance.toml ({info['reason_code']}). "
                         f"{info.get('action') or action(info['error'])}") from None
    cfg.update(root=root, state=state, folder=pilot.state_directory(state / "maintenance", root, location="maintenance"))
    result = run(cfg, "update-astronomy", manual=True)
    if "limit_days" in result:
        print(f"IERS monitoring uses a {result['limit_days']}-day prediction limit "
              f"and a {cfg['polar_lag_days']}-day polar motion lag limit.", flush=True)
    for warning in result["warnings"]:
        print(f"[WARN] {warning}", flush=True)
    if result.get("action"):
        print(result["action"], flush=True)
    if result["errors"]:
        if result["error"] == "BUSY":
            raise ValueError("Pilot busy. Check status before retrying.")
        raise ValueError(f"IERS update failed ({result['error']}). Check refresh.log and maintenance status.")
    if result.get("notification") == "FAILED":
        raise ValueError("IERS update verified but notification delivery failed. Check the alert adapter.")


def run(cfg, job, selected=None, *, manual=False):
    started = monotonic()
    report = dict(job=job, started=now().isoformat(), warnings=[], errors=0)
    if manual and job != "update-astronomy":
        raise ValueError("Manual override is restricted to IERS A/B.")
    if job == "update-astronomy":
        report["source"] = "manual" if manual else "maintenance"
    if not manual and job != "status" and not enabled(cfg, job):
        return dict(report, status="DISABLED")
    exclusive = job in ("backup", "restore-test", "verify", "retention") or (job == "health" and uses_storage(cfg))
    group = "storage" if exclusive else job
    try:
        operation = pilot.lock(cfg["state"] / "operation.lock") if job == "update-astronomy" else nullcontext()
        with pilot.lock(cfg["folder"] / (group + ".lock")), operation:
            prior = read(cfg, job)
            for key in ("success", "tested", "last_snapshot", "last_degraded_snapshot", "point_utc",
                        "coverage_utc", "snapshot_utc", "verified_utc"):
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
            except KeyboardInterrupt:
                if job == "update-astronomy":
                    save(cfg, job, dict(report, status="ERROR", errors=1, error="INTERRUPTED", finished=now().isoformat()))
                raise
            except Exception as exc:
                report.update(diagnostic(exc), errors=1, status="ERROR")
                if job == "backup":
                    report.setdefault("technical_status", "FAILED")
                    if report["error"] in ("HISTORY_PATH", "HISTORY_ID", "UNSAFE_ENTRY"):
                        report.update(history_status="UNSAFE", technical_status="ABORTED")
                    elif "history_status" not in report:
                        report.update({k: prior[k] for k in HISTORY_FIELDS if k in prior})
            report.update(seconds=round(monotonic() - started, 3), finished=now().isoformat())
            actions = []
            if "LEAPS_EXPIRED" in report["warnings"]:
                actions.append("Run ./start_archive.sh update-leap-seconds")
            if "RELOAD_REQUIRED" in report["warnings"]:
                actions.append("Save sessions, wait for reductions, then schedule ./start_archive.sh restart")
            if actions:
                report["action"] = "\n".join(filter(None, [report.get("action"), *actions]))
            if job != "status":
                if report["warnings"] or report["errors"]:
                    report["notification"] = notify(cfg, report)
                save(cfg, job, report)
    except Exception as exc:
        report.update(diagnostic(exc), errors=1, status="ERROR", finished=now().isoformat())
        if job != "status":
            report["notification"] = notify(cfg, report)
    return report


def show_schedule(info):
    print(info["diagnostic"])
    for name, row in info["timers"].items():
        print(f"rt4-maintenance@{name:17} {row['calendar']:36} "
              f"configured={row['configured']} installed={row['installed']} active={row['active']} next={row['next']}")


def show_status(report):
    print("RT4 Observatory Maintenance")
    if update := report.get("iers_update"):
        print("Latest IERS A/B update ", update.get("source", "legacy"), update.get("status"),
              update.get("started", "unknown"), "last success", update.get("success", "never"))
        if update.get("error"):
            print("IERS A/B failure       ", update.get("failure_reason") or update["error"])
    for group in ("jobs", "resources"):
        for name, value in report.get(group, {}).items():
            print(f"{name:23} {value}")
    labels = {"expires": "Leap seconds expire UTC",
              "backup_age_hours": "Snapshot age (hours)", "coverage_age_hours": "Coverage age (hours)",
              "verified_utc": "Integrity checked", "history_status": "Replacement history", "restore_utc": "Last trial"}
    for key, label in labels.items():
        if report.get(key) is not None:
            print(f"{label:23} {report[key]}")
    if "target" in report:
        print(f"Backup storage          {report['target']['used_percent']}% used")
    if "schedule" in report:
        info = report["schedule"]
        print("Scheduler              ", info["scheduler"])
        print(info["diagnostic"])
    for warning in report.get("warnings", []):
        print("WARNING", warning)
    if report.get("action") and not report.get("error"):
        print(report["action"])
    if report.get("error"):
        show_failure(report)


def action(error, *, resource=None):
    if error == "FILE_MODE" and resource:
        return (f"Verify ownership and permissions of the file {resource}. "
                "Use 0600 for the file only. Keep the directory at 0700.")
    return {
        "FILE_MODE": "Verify ownership. For your own file use chmod 0600. For a managed file contact the administrator.",
        "FILE_OWNER": "Run as the owning pilot user or contact the administrator. Do not change ownership blindly.",
        "FILE_TYPE": "Check the installation and supply a private regular file.",
        "FILE_LINKS": "Use a separate private file with one link.",
        "FILE_SYMLINK": "Ask the administrator to provision a regular file without links.",
        "INVALID_CONFIG_PATH": "Use a checkout with a real configs directory.",
        "INVALID_PATH": "Check the absolute path and remove symlink components from the setting.",
        "PATH_OVERLAP": "Use separate locations and keep the password outside the backup volume.",
        "MOUNT_MISSING": "Verify the original volume with its administrator. Do not initialize a replacement.",
        "CONFIG_ENCODING": "Save the configuration as UTF-8.",
        "TOML_SYNTAX": "Check quoting and brackets against configs/maintenance.toml.example.",
        "UNKNOWN_SETTING": "Compare the keys with configs/maintenance.toml.example.",
        "INVALID_LIMIT": "Use an unquoted integer greater than zero.",
        "NOTIFY_CONFIG": "Set both an absolute notify executable and a recipient, or omit both.",
        "ARCHIVE_CONFIG": "Set RT4_ARCHIVE_ROOT to the absolute archive directory.",
        "INVALID_REFRESH_INTERVAL": "Set RT4_ARCHIVE_REFRESH_INTERVAL to a nonnegative integer in seconds.",
        "INVALID_UPLOAD_LIMIT": "Set RT4_ARCHIVE_MAX_UPLOAD_FILES to an integer from 1 through 10000.",
        "ARCHIVE_SYNTAX": "Use one literal KEY=value per line.",
        "ARCHIVE_LITERAL": "Remove command substitutions and control bytes from the setting.",
        "ARCHIVE_UNKNOWN_KEY": "Compare the key with configs/archive.conf.example.",
        "ARCHIVE_EMPTY": "Supply a nonempty value or remove the setting to use the fallback.",
        "ARCHIVE_READ": "Check read access and parent directory permissions for the pilot user.",
        "ARCHIVE_FILE_TYPE": "Provide a regular, readable archive.conf file.",
        "ARCHIVE_TARGET": "Verify that the archive.conf target exists.",
        "STATE_OVERLAP": "Use separate, non-overlapping archive and state directories.",
        "STATE_PERMISSIONS": "Verify the state directory owner and mode 0700 with the administrator.",
        "STATE_OWNER": "Check the pilot account and directory ownership with the administrator.",
        "STATE_TYPE": "Check the configured directory and its parent with the administrator.",
        "INVALID_STATE_RECORD": "Review the named record with the administrator before retrying.",
        "SETUP_REQUIRED": "Review the enabled storage jobs and run maintenance setup.",
        "REPOSITORY_ID": "Check the pinned repository identity against the recovery record.",
        "BACKUP_DIRECTORY_MISSING": "Verify the original volume and backup_directory before retrying.",
        "MISSING_PATH": "Check that the required file or directory exists in this installation.",
        "PERMISSION_DENIED": "Check pilot user access and parent directory traversal with the administrator.",
        "BUSY": "Wait for the other operation to finish and retry. Do not delete the lock.",
        "SYSTEMD_USER_FAILED": "Check systemctl --user status and maintenance schedule before retrying.",
        "TTY_REQUIRED": "Run maintenance setup in an interactive terminal.",
        "INVALID_BOOLEAN": "Use unquoted true or false in configs/maintenance.toml.",
        "FOREIGN_UNIT": "Review existing user units and drop-ins. RT4 will not replace them.",
        "INVALID_PASSWORD": "Use a nonempty password without leading or trailing whitespace.",
        "KNOWN_REPOSITORY_MISSING": "Check the original mounted volume and pinned repository before retrying.",
        "WRONG_REPOSITORY": "Stop and check the volume against the escrowed identity record.",
        "NO_CHECKED_SNAPSHOT": "Review maintenance snapshots and backup errors. Preserve any rescue copies.",
        "RESTIC_MISSING": "Verify the official Restic release checksum, install in ~/.local/bin and repeat setup. "
                          "See docs/archive-maintenance.md.",
        "SYSTEMD_USER_UNAVAILABLE": "Check the user session bus. Manual jobs still work.",
        "SYSTEM_SCHEDULE_CONFLICT": "Confirm the system timers are inactive and disabled before enabling user timers.",
        "FUSE_UNAVAILABLE": "Use maintenance restore or ask the host administrator about FUSE access.",
        "INVENTORY_MISMATCH": "Keep the extraction isolated. Check file hashes, ownership, groups and modes.",
        "NEW_TARGET_REQUIRED": "Choose a new directory under an existing parent outside the archive.",
        "WRONG_PASSWORD": "Check the independent password copy. Existing repository keys are unchanged.",
        "CANCELLED": "Operation cancelled.",
    }.get(error, "Check access, configuration and docs/archive-maintenance.md. Run ./start_archive.sh maintenance setup.")


def main():
    from . import maintenance_recovery as recovery, maintenance_schedule as scheduler, maintenance_setup

    os.umask(0o077)
    manual = ("mount", "unmount", "restore", "snapshots")
    parser = argparse.ArgumentParser(prog="./start_archive.sh maintenance")
    parser.add_argument("job", choices=(*JOBS, *manual, "setup", *scheduler.ACTIONS))
    parser.add_argument("--snapshot", help="Checked snapshot ID (default latest)")
    parser.add_argument("--target", help="New directory for restore or mount")
    parser.add_argument("--include", help="Literal file or directory relative to the FITS root")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    job = args.job
    if args.snapshot and job not in ("restore-test", "restore"):
        parser.error("--snapshot requires restore or restore-test")
    if args.target and job not in ("mount", "restore"):
        parser.error("--target requires mount or restore")
    if args.include is not None and job != "restore":
        parser.error("--include requires restore")
    try:
        if job == "schedule" or job in scheduler.ACTIONS:
            cfg = options()
            if job == "schedule":
                info = scheduler.schedule(cfg)
            else:
                with pilot.lock(Path("configs/.maintenance-schedule.lock")):
                    info = scheduler.manage(cfg, job)
            if args.json:
                print(json.dumps(info))
            else:
                show_schedule(info)
            return 0
        if job == "setup":
            with redirect_stdout(sys.stderr) if args.json else nullcontext():
                maintenance_setup.setup(settings())
            if args.json:
                print(json.dumps(dict(job=job, status="OK", errors=0)))
            return 0
        if job not in ("status", "unmount") and not enabled(options(), job):
            report = dict(job=job, status="DISABLED", errors=0, warnings=[])
        elif job in manual:
            with redirect_stdout(sys.stderr) if args.json else nullcontext():
                data = recovery.operate(settings(), args)
            if data is not None:
                print(json.dumps(data))
            elif args.json:
                print(json.dumps(dict(job=job, status="OK", errors=0)))
            return 0
        else:
            cfg = settings()
            report = run(cfg, job, args.snapshot)
            if job == "status":
                report["schedule"] = scheduler.schedule(cfg)
    except (Exception, KeyboardInterrupt) as exc:
        report = dict(job=job, status="ERROR", errors=1, **diagnostic(exc))
        if job == "install" and (report["stage"] in ("configuration", "lock")
                                 or report["error"] == "SYSTEMD_USER_UNAVAILABLE"):
            report["effect"] = "No maintenance timers were installed."
    if report.get("error"):
        report.setdefault("action", action(report["error"]))
    if report.get("error") and sys.stdout.isatty() and not args.json and job != "status":
        show_failure(report)
    elif job == "status" and sys.stdout.isatty() and not args.json:
        show_status(report)
    else:
        print(json.dumps(report, sort_keys=True, indent=2 if job == "status" else None))
    if report.get("error") == "HISTORY_REVIEW_REQUIRED" and report.get("notification") != "FAILED":
        return DEGRADED_EXIT
    return int(bool(report["errors"]) or report.get("notification") == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
