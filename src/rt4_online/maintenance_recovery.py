"""Read-only browsing and explicit extraction to new private destinations."""

import os
from pathlib import Path
import re
import shutil
import signal
import sys
from tempfile import TemporaryDirectory
from time import sleep

import psutil

from . import maintenance_backup as storage, pilot
from .maintenance_backup import require
from .maintenance_config import absolute, read, save, separate, storage_settings
from .maintenance_setup import confirm


def listing(cfg, restic):
    items = restic("snapshots", json_output=True) or []
    tested = read(cfg, "restore-test")
    rows = []
    latest = True
    for item in sorted(items, key=lambda s: s["time"], reverse=True):
        tags = item.get("tags", [])
        degraded = "rt4-degraded" in tags
        if not degraded and "rt4-checked" not in tags:
            continue
        rows.append(dict(id=item["id"], time=item["time"], size=item.get("summary", {}).get("total_bytes_processed"),
                         state="DEGRADED" if degraded else "checked", latest=latest and not degraded,
                         tested=tested.get("success") if item["id"] == tested.get("tested") else None))
        if not degraded:
            latest = False
    return rows


def table(rows):
    print("  #  Created                              ID            State           Bytes  Recovery")
    for number, item in enumerate(rows, 1):
        info = "DEFAULT " if item["latest"] else ""
        if item["tested"]:
            info += "last trial " + item["tested"]
        print(f"{number:3}  {item['time']:35}  {item['id'][:12]}  {item['state']:9} {item['size'] or '-':>11}  {info}")
    if not rows:
        print("No RT4 snapshots.")


def choose(rows, selected, interactive):
    if not selected and interactive:
        table(rows)
        choice = input("Snapshot number [latest checked]: ").strip()
        if choice:
            require(choice.isdecimal() and 1 <= int(choice) <= len(rows), "INVALID_SELECTION")
            selected = rows[int(choice) - 1]["id"]
    if selected:
        matches = [r for r in rows if len(selected) >= 8 and r["id"].startswith(selected)]
    else:
        matches = [r for r in rows if r["latest"]]
    require(len(matches) == 1 and matches[0]["state"] == "checked", "NO_CHECKED_SNAPSHOT")
    return matches[0]


def destination(cfg, value):
    path = absolute(Path(value).expanduser())
    separate(path, [cfg[k] for k in ("root", "state", "work", "mount", "repository", "password_file")])
    separate(path, [Path.cwd()])
    require(path.parent.is_dir() and not os.path.lexists(path), "NEW_TARGET_REQUIRED")
    return path


def scope(manifest, include):
    if include is None:
        return None, manifest["entries"]
    path = Path(include)
    require(path.parts and not path.is_absolute() and ".." not in path.parts
            and not any(c in include for c in "*?[]\\\n\r"), "INVALID_INCLUDE")
    name = "fits/" + str(path)
    entries = manifest["entries"]
    require(name in entries, "INCLUDE_NOT_FOUND")
    return name, {k: v for k, v in entries.items() if k == name or k.startswith(name + "/")}


def manual_restore(cfg, restic, args):
    interactive = sys.stdin.isatty()
    item = choose(listing(cfg, restic), args.snapshot, interactive)
    target = args.target
    if not target and interactive:
        target = input("New destination directory: ").strip()
    require(target, "TARGET_REQUIRED")
    path = destination(cfg, target)
    manifest = storage.snapshot_manifest(restic, item)
    prefix, expected = scope(manifest, args.include)
    size = sum(v.get("size", 0) + 4096 for v in expected.values())
    if not prefix:
        size = max(size, item["size"] or 0)
    print(f"Snapshot {item['id']}  {item['time']}\nDestination {path}\nScope {prefix or 'full archive'}"
          f"\nEstimated {size} bytes. Ownership and groups depend on local privileges.", file=sys.stderr)
    storage.space(path.parent, cfg, size)
    if interactive:
        require(confirm("Restore to this new directory?"), "CANCELLED")
    result = dict(snapshot=item["id"], target=str(path), scope=prefix or "full")
    storage.verify_repository(restic, result)
    save(cfg, "manual-check", {"verified_utc": result["verified_utc"]})
    path.mkdir(mode=0o700)
    filters = ["--include", "/data/" + prefix] if prefix else []
    restic("restore", item["id"], "--target", path, "--verify", "--overwrite", "never", *filters)
    if prefix:
        actual = storage.inventory(path / "data")
        require(all(actual.get(k) == v for k, v in expected.items())
                and all(k in expected or prefix.startswith(k + "/") for k in actual), "INVENTORY_MISMATCH")
        result["files"] = sum("sha256" in i for i in expected.values())
    else:
        with TemporaryDirectory(dir=cfg["work"]) as temp:
            result.update(storage.validate_restore(path, Path(temp)))
    return result


def mount_id(path):
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        name = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        if name == str(path):
            kind = fields[fields.index("-") + 1]
            require(kind.startswith("fuse") and "ro" in fields[5].split(","), "FOREIGN_MOUNT")
            return fields[0]
    return None


def mount(cfg, restic, target):
    require(os.access("/dev/fuse", os.R_OK | os.W_OK) and
            (shutil.which("fusermount3") or shutil.which("fusermount")), "FUSE_UNAVAILABLE")
    path = destination(cfg, target or Path.home() / "rt4-backup-view")
    path.mkdir(mode=0o700)
    try:
        with restic("mount", path, foreground=True) as child:
            try:
                for _ in range(300):
                    require(child.poll() is None, "MOUNT_FAILED")
                    identity = mount_id(path)
                    if identity:
                        break
                    sleep(0.1)
                require(identity, "MOUNT_TIMEOUT")
                save(cfg, "mount", dict(pid=child.pid, birth=psutil.Process(child.pid).create_time(),
                                        path=str(path), identity=identity))
                print(f"Read-only repository at {path}. Press Ctrl+C to unmount.", flush=True)
                child.wait()
            finally:
                if child.poll() is None:
                    child.send_signal(signal.SIGINT)
                    child.wait()
    finally:
        if not os.path.ismount(path):
            path.rmdir()
            save(cfg, "mount", {})


def unmount(cfg):
    """Signal only the exact foreground Restic process. Never unmount by pathname."""
    record = read(cfg, "mount")
    require(record and mount_id(record["path"]) == record["identity"], "NO_OWNED_MOUNT")
    process = psutil.Process(record["pid"])
    require(process.create_time() == record["birth"] and process.uids().effective == os.getuid()
            and process.cmdline()[-2:] == ["mount", record["path"]], "FOREIGN_MOUNT")
    process.send_signal(signal.SIGINT)
    process.wait(timeout=30)
    require(not mount_id(record["path"]), "UNMOUNT_FAILED")


def operate(cfg, args):
    if args.job == "unmount":
        return unmount(cfg)
    if not (cfg["backup_enabled"] or cfg["restore_test_enabled"]):
        return {"job": args.job, "status": "DISABLED", "errors": 0}
    storage_settings(cfg)
    lock = "mount.lock" if args.job == "mount" else "storage.lock"
    with pilot.lock(cfg["folder"] / lock), storage.repository(cfg) as (restic, _):
        if args.job == "mount":
            return mount(cfg, restic, args.target)
        if args.job == "snapshots":
            rows = listing(cfg, restic)
            return rows if args.json else table(rows)
        return manual_restore(cfg, restic, args)
