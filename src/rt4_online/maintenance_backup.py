"""Private, consistent staging for a dedicated mounted Restic repository."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from importlib.metadata import distributions, version
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4
from zipfile import ZipFile

from . import create_app, pilot
from .archive_live import LiveArchive, metadata, publication_lock, refresh, refresh_lock
from .datasets import load_dataset
from .flags import ArchiveFlags, FITS_NAME
from .transitions import load_registry, registry_path


class Failure(Exception):
    """Only fixed diagnostic codes are suitable for the journal."""


def require(condition, code):
    if not condition:
        raise Failure(code)


def usage(path, minimum, extra=0):
    disk = shutil.disk_usage(path)
    return dict(free=disk.free, used_percent=round(100 * disk.used / disk.total, 1),
                low=disk.free < minimum + extra)


def space(path, cfg, extra=0):
    require(not usage(path, cfg["min_free_bytes"], extra)["low"], "LOW_SPACE")


def check_device(cfg, device):
    require(device == cfg["mount"].stat().st_dev and device != cfg["root"].stat().st_dev
            and device != cfg["state"].stat().st_dev and device != cfg["work"].stat().st_dev,
            "TARGET_DEVICE")


@contextmanager
def repository(cfg):
    """Pin the approved filesystem for every subprocess, even across a lazy unmount."""
    mount, repo = cfg["mount"], cfg["repository"]
    require(os.path.ismount(mount) and mount.resolve(strict=True) == mount, "MOUNT_MISSING")
    require(repo.is_relative_to(mount) and repo != mount and repo.resolve(strict=True) == repo, "TARGET_PATH")
    pilot.private_file(cfg["password_file"])
    fd = os.open(repo, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(os.path.ismount(mount) and os.path.samestat(repo.stat(), os.fstat(fd)), "MOUNT_MISSING")
        check_device(cfg, os.fstat(fd).st_dev)
        target = f"/proc/self/fd/{fd}"

        def restic(*args, json_output=False, cwd=None):
            # No inherited RESTIC_* options, interactive passwords or backend diagnostics.
            result = subprocess.run(
                ["restic", "--no-cache", "-r", target, "-p", cfg["password_file"],
                 *(["--json"] if json_output else []), *args],
                pass_fds=(fd,), cwd=cwd, env={"PATH": os.environ["PATH"], "TMPDIR": str(cfg["work"]), "TZ": "UTC"},
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            require(result.returncode == 0, "RESTIC_" + args[0].upper() + "_FAILED")
            if json_output:
                return json.loads(result.stdout)
            return result.stdout

        require(json.loads(restic("cat", "config"))["id"] == cfg["repository_id"], "WRONG_REPOSITORY")
        yield restic, Path(target)
    finally:
        os.close(fd)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def inventory(folder):
    result = {}
    for directory, dirs, files in os.walk(folder, onerror=raise_error):
        for name in dirs + files:
            path = Path(directory) / name
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "UNSAFE_ENTRY")
            entry = dict(mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, gid=info.st_gid)
            if stat.S_ISREG(info.st_mode):
                entry.update(size=info.st_size, sha256=digest(path))
            result[path.relative_to(folder).as_posix()] = entry
    return result


def raise_error(error):
    raise error


def estimate(folder, permissions, prefix):
    size = 0
    device = folder.stat().st_dev
    for directory, dirs, files in os.walk(folder, onerror=raise_error):
        for name in dirs + files:
            path = Path(directory) / name
            info = path.lstat()
            require((stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    and info.st_dev == device, "UNSAFE_ENTRY")
            permissions[f"{prefix}/{path.relative_to(folder)}"] = (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)
            size += info.st_size + 4096
    return size


def capture(cfg, data):
    root, state = cfg["root"], cfg["state"]
    index = state / "index.zip"
    config, raw = pilot.configuration_file()
    require(config and raw and config.resolve() == config, "ARCHIVE_CONFIG")
    values = pilot.configuration(quiet=True)
    require(Path(values["RT4_ARCHIVE_ROOT"]).expanduser() == root
            and Path(values["RT4_ARCHIVE_STATE"]).expanduser() == state, "CONFIG_CHANGED")
    pilot.listener_for(values)
    record = pilot.running(state)
    require(not record or record["root"] == str(root), "PILOT_MISMATCH")
    sources = {"fits": root, "index.zip": index, "archive.conf": config,
               "transitions.yaml": registry_path(), "uv.lock": Path.cwd() / "uv.lock"}
    start = monotonic()
    with refresh_lock(index), publication_lock(root, index, readonly=True):
        point = datetime.now(timezone.utc).isoformat()
        for name in ("index.zip.versions", "index.zip.history"):
            if os.path.lexists(state / name):
                sources[name] = state / name
        size = 0
        permissions = {}
        for name, path in sources.items():
            require(path.resolve(strict=True) == path and (path.is_dir() or path.is_file()), "UNSAFE_ENTRY")
            info = path.stat()
            permissions[name] = (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)
            size += estimate(path, permissions, name) if path.is_dir() else info.st_size
        space(data, cfg, size)
        # An independent local copy. No hard links back to a writer, no remote I/O under flock.
        for name, path in sources.items():
            subprocess.run(["cp", "-a", "--reflink=auto", "--", path, data / name],
                           check=True, stderr=subprocess.DEVNULL)
        require(pilot.configuration_file() == (config, raw) and (data / "archive.conf").read_text() == raw
                and pilot.configuration(quiet=True) == values, "CONFIG_CHANGED")
    elapsed = round(monotonic() - start, 3)
    entries = inventory(data)
    require(permissions == {k: (v["mode"], v["uid"], v["gid"]) for k, v in entries.items()}, "STAGING_PERMISSIONS")
    return dict(point_utc=point, lock_seconds=elapsed, root=str(root), entries=entries,
                overrides={k: os.environ[k] for k in pilot.DEFAULTS if k in os.environ},
                effective=values, config=str(config), registry=str(sources["transitions.yaml"]),
                revision=pilot.revision(), python=sys.version, application=version("rt4-online"),
                packages={d.name: d.version for d in distributions()})


def catalogue(index, root, entries, policy):
    with ZipFile(index) as zipped:
        info = metadata(zipped, root)
        require(info["transition_digest"] == policy and info["datasets"], "REGISTRY_OR_EMPTY")
        cache = json.loads(zipped.read("cache.json"))
        fits = {name[5:]: item["sha256"] for name, item in entries.items()
                if name.startswith("fits/") and "sha256" in item and FITS_NAME.search(name)}
        flags = {name[5:]: item["sha256"] for name, item in entries.items()
                 if name.startswith("fits/") and name.endswith("/flagged_obs.dat")}
        require(fits and fits == {k: v["row"].get("sha256") for k, v in cache.items()}
                and flags == info["auxiliary"]["flags"], "INDEX_OUT_OF_SYNC")
        products = [item["row"] for item in cache.values() if "mjd_utc" in item["row"]]
        last = max(products, key=lambda row: row["mjd_utc"])
        membership = {}
        for key in info["datasets"]:
            entry = json.loads(zipped.read(f"datasets/{key}.json"))
            membership[key] = [info["datasets"][key], entry]
        return dict(products=len(fits), flags=len(flags), latest_mjd_utc=last["mjd_utc"],
                    latest_date_obs=last["header"]["DATE-OBS"], datasets=len(membership),
                    review=info["stats"]["review_files"],
                    membership=sha256(json.dumps(membership, sort_keys=True).encode()).hexdigest())


def snapshots(restic):
    items = restic("snapshots", "--tag", "rt4-checked", json_output=True) or []
    return sorted(items, key=lambda s: s["time"], reverse=True)


def backup(cfg, restic, target):
    space(cfg["root"], cfg)
    space(cfg["state"], cfg)
    space(target, cfg)
    with TemporaryDirectory(dir=cfg["work"]) as temp:
        stage = Path(temp)
        data = stage / "data"
        data.mkdir()
        manifest = capture(cfg, data)
        entries = manifest["entries"]
        policy = load_registry(data / "transitions.yaml").digest
        summary = catalogue(data / "index.zip", cfg["root"], entries, policy)
        size = sum(item.get("size", 0) for item in entries.values())
        manifest.update(summary=summary, bytes=size)
        (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
        space(target, cfg, size)
        content = sha256(json.dumps([entries, manifest["effective"], manifest["revision"],
                                     manifest["packages"]], sort_keys=True).encode()).hexdigest()
        previous = snapshots(restic)
        unchanged = bool(previous and content in previous[0]["tags"])
        run = uuid4().hex
        restic("backup", "--tag", run, "--tag", content, "--host", "rt4", ".", cwd=stage)
        restic("check", "--read-data")
        # A partial backup (including Restic exit 3) is never selected by restore.
        pending, = restic("snapshots", "--tag", run, json_output=True)
        restic("tag", "--add", "rt4-checked", pending["id"])
        current, = restic("snapshots", "--tag", run, json_output=True)
        return dict(snapshot=current["id"], unchanged=unchanged, bytes=size, point_utc=manifest["point_utc"],
                    lock_seconds=manifest["lock_seconds"], **summary)


def verify_history(data, source_root, scratch):
    from .archive_pilot import read_observation

    versions = data / "index.zip.versions"
    count = 0
    changes = {}
    if not versions.exists():
        return count
    for folder in versions.iterdir():
        require(re.fullmatch("[0-9a-f]{32}", folder.name), "HISTORY_ID")
        manifest = json.loads((folder / "manifest.json").read_bytes())
        outcome = json.loads((folder / "outcome.json").read_bytes())
        require(folder.name == manifest["transaction"] == outcome["transaction"]
                and outcome["outcome"] in ("committed", "rolled_back")
                and manifest["root"] == source_root and manifest["observations"], "HISTORY_OUTCOME")
        originals = set()
        for row in manifest["observations"]:
            name = row["backup"]
            dest = Path(row["destination"])
            require(re.fullmatch("[0-9a-f]{32}", row["id"]) and name == row["id"] + ".fits"
                    and name not in originals and not dest.is_absolute() and ".." not in dest.parts,
                    "HISTORY_PATH")
            originals.add(name)
            if outcome["outcome"] == "committed":
                changes.setdefault(dest, []).append((manifest["utc"], row["previous"]["sha256"], row["new"]["sha256"]))
            fd = os.open(folder, os.O_DIRECTORY)
            try:
                old = read_observation(fd, Path(name), scratch / "previous.fits", strict=True)
            finally:
                os.close(fd)
            for key in ("sha256", "size_bytes", "mjd_utc"):
                require(old[key] == row["previous"][key], "PREVIOUS_FITS")
            count += 1
        require(originals == {p.name for p in folder.glob("*.fits")}, "HISTORY_INCOMPLETE")
    for dest, records in changes.items():
        ordered = sorted(records)
        for before, after in zip(ordered, ordered[1:]):
            require(before[2] == after[1], "HISTORY_CHAIN")
        require(digest(data / "fits" / dest) == ordered[-1][2], "HISTORY_HEAD")
    return count


def producer_groups(index):
    with ZipFile(index) as zipped:
        cache = json.loads(zipped.read("cache.json"))
    return {path: tuple((hdu, key, str(value)) for hdu, key, value, _ in (item.get("audit") or {}).get("cards", [])
                        if key in ("SOFTWARE", "VERSION", "RT4TUNE"))
            for path, item in cache.items()}


def open_samples(root, index):
    choices, _ = LiveArchive(root, index, None, enable_all=True).snapshot()
    bands = {}
    resources = create_app().extensions["resources"]
    for key, dataset in choices.items():
        if dataset.excluded_count != len(dataset.members):
            bands.setdefault(dataset.location[1], []).append(key)
    require(bands, "NO_ACTIVE_DATA")
    producers = producer_groups(index)
    examples = {}
    selected = set()
    for keys in bands.values():
        # Include both ends of the observing history and the most varied tuning.
        for score in (lambda d: -d.members[0].mjd_utc, lambda d: d.members[-1].mjd_utc,
                      lambda d: len({m.transition.rest_frequency_hz for m in d.members}),
                      lambda d: len(d.members)):
            selected.add(max(keys, key=lambda k: score(choices[k])))
        for key in keys:
            for member in choices[key].members:
                examples.setdefault(producers[str(member.path)], key)
    selected.update(examples.values())
    mixed_rest = mixed_grids = 0
    for key in sorted(selected):
        dataset = choices[key]
        with resources.begin("load") as ticket:
            loaded = load_dataset(dataset.members, reservation=ticket)
            flags = ArchiveFlags.from_archive(loaded, dataset, ticket)
            require(len(flags.excluded) == dataset.excluded_count, "EXCLUSION_MISMATCH")
            active = flags.active_dataset()
            mixed_rest += len({m.transition.rest_frequency_hz for m in dataset.members}) > 1
            mixed_grids += len({(len(s.velocity_table), s.velocity_table[0], s.velocity_table[-1])
                                for s in active._spectra}) > 1
            del active, flags, loaded
    return dict(bands=sorted(bands), opened=len(selected), producer_groups=len(examples),
                mixed_rest=mixed_rest, mixed_grids=mixed_grids)


def validate_restore(stage, scratch):
    manifest = json.loads((stage / "manifest.json").read_bytes())
    data = stage / "data"
    entries = inventory(data)
    require(entries == manifest["entries"], "INVENTORY_MISMATCH")
    config = data / "archive.conf"
    values = pilot.parse_configuration(config, config.read_text(), manifest["overrides"])
    require(values == manifest["effective"] and str(Path(values["RT4_ARCHIVE_ROOT"]).expanduser()) == manifest["root"]
            and (data / "uv.lock").stat().st_size, "ARCHIVE_CONFIG")
    pilot.listener_for(values)
    previous = verify_history(data, manifest["root"], scratch)
    registry = data / "transitions.yaml"
    policy = load_registry(registry).digest
    root = data / "fits"
    # The archived ZIP and old inode tuples are evidence. Build an independent generation.
    index = scratch / "rebuilt.zip"
    key = "RT4_ARCHIVE_TRANSITIONS_FILE"
    before = os.environ.get(key)
    os.environ[key] = str(registry)
    try:
        refresh(root, index)
        actual = catalogue(index, root, entries, policy)
        require(actual == manifest["summary"], "REBUILT_INDEX_MISMATCH")
        samples = open_samples(root, index)
    finally:
        if before is None:
            del os.environ[key]
        else:
            os.environ[key] = before
    return dict(point_utc=manifest["point_utc"], files=sum("sha256" in i for i in entries.values()),
                previous=previous, history_mode="EVIDENCE_ONLY" if previous else "EMPTY",
                **actual, **samples)


def select_snapshot(restic, selected):
    items = snapshots(restic)
    if selected:
        items = [item for item in items if item["id"] == selected]
    require(items, "NO_CHECKED_SNAPSHOT")
    return items[0]


def restore(cfg, restic, target, selected=None):
    item = select_snapshot(restic, selected)
    space(cfg["work"], cfg, item["summary"]["total_bytes_processed"] * 2)
    restic("check", "--read-data")
    with TemporaryDirectory(dir=cfg["work"]) as temp:
        scratch = Path(temp)
        stage = scratch / "restore"
        started = monotonic()
        restic("restore", item["id"], "--target", stage, "--verify")
        elapsed = round(monotonic() - started, 3)
        return dict(snapshot=item["id"], restore_seconds=elapsed, **validate_restore(stage, scratch))


def retention(cfg, restic, protected):
    # Restic does the calendar grouping. Never run destructive forget/prune from this service.
    latest = select_snapshot(restic, None)["id"]
    if protected:
        select_snapshot(restic, protected)
    groups = restic("forget", "--dry-run", "--tag", "rt4-checked", "--group-by", "host",
                    "--keep-daily", str(cfg["daily"]), "--keep-weekly", str(cfg["weekly"]),
                    "--keep-monthly", str(cfg["monthly"]), json_output=True)
    candidates = [s["id"] for group in groups for s in group.get("remove") or []
                  if s["id"] not in (latest, protected)]
    return dict(dry_run=True, protected=protected, candidates=candidates if protected else [])
