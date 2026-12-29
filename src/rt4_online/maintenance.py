"""One-shot jobs for the Linux pilot. Scheduling and retries belong to systemd."""

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from . import maintenance_backup as storage, pilot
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
    if isinstance(exc, Failure):
        return str(exc)
    if isinstance(exc, BlockingIOError) or isinstance(exc.__context__, BlockingIOError):
        return "BUSY"
    if isinstance(exc, PermissionError):
        return "PERMISSION_DENIED"
    if isinstance(exc, FileNotFoundError):
        return "MISSING_PATH"
    return type(exc).__name__


def manual_update(root, state):
    """Use the same A/B record even without a maintenance configuration or timer."""
    # Bypass only the job switch. Read the same limits and notification policy
    # without resolving backup storage or changing the pilot's selected paths.
    try:
        cfg = options()
    except (Failure, TypeError) as exc:
        raise ValueError(f"Invalid configs/maintenance.toml ({error_code(exc)}).") from exc
    cfg.update(root=root, state=state, folder=pilot.state_directory(state / "maintenance", root))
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
                report.update(error=error_code(exc), errors=1, status="ERROR")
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
        report.update(error=error_code(exc), errors=1, status="ERROR", finished=now().isoformat())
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
        print("ERROR", report["error"], report.get("action", ""))


def action(error):
    return {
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
            maintenance_setup.setup(settings())
            return 0
        if job not in ("status", "unmount") and not enabled(options(), job):
            report = dict(job=job, status="DISABLED", errors=0, warnings=[])
        elif job in manual:
            data = recovery.operate(settings(), args)
            if data is not None:
                print(json.dumps(data))
            return 0
        else:
            cfg = settings()
            report = run(cfg, job, args.snapshot)
            if job == "status":
                report["schedule"] = scheduler.schedule(cfg)
    except (Exception, KeyboardInterrupt) as exc:
        code = "CANCELLED" if isinstance(exc, (KeyboardInterrupt, EOFError)) else error_code(exc)
        report = dict(job=job, status="ERROR", errors=1, error=code)
    if report.get("error"):
        report.setdefault("action", action(report["error"]))
    if job == "status" and sys.stdout.isatty() and not args.json:
        show_status(report)
    else:
        print(json.dumps(report, sort_keys=True, indent=2 if job == "status" else None))
    if report.get("error") == "HISTORY_REVIEW_REQUIRED" and report.get("notification") != "FAILED":
        return DEGRADED_EXIT
    return int(bool(report["errors"]) or report.get("notification") == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
