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

from . import archive_db, create_app, pilot
from .archive import SHA256, unique_fields
from .archive_live import LiveArchive, metadata, publication_lock, refresh, refresh_lock
from .datasets import load_dataset
from .flags import ArchiveFlags, FITS_NAME
from .transitions import load_registry, registry_path


class Failure(Exception):
    """Only fixed diagnostic codes are suitable for the journal."""


@contextmanager
def diagnostic_field(name):
    """Only callers' fixed labels may be published, never file paths or TOML keys."""
    try:
        yield
    except (ValueError, OSError, TypeError, RuntimeError) as exc:
        exc.maintenance_field = name
        raise


def require(condition, code, *, field=None):
    if not condition:
        error = Failure(code)
        error.maintenance_field = field
        raise error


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


def restic_binary():
    binary = shutil.which("restic") or shutil.which(str(Path.home() / ".local/bin/restic"))
    require(binary, "RESTIC_MISSING")
    return str(Path(binary).absolute())


def check_mount(cfg):
    mount = cfg["mount"]
    require(os.path.ismount(mount) and mount.resolve(strict=True) == mount, "MOUNT_MISSING")
    check_device(cfg, mount.stat().st_dev)


@contextmanager
def pinned_repository(cfg, *, create=False, secret=None):
    """Only setup may create a child of an already open, approved volume."""
    mount, repo = cfg["mount"], cfg["repository"]
    check_mount(cfg)
    require(repo.is_relative_to(mount) and repo != mount and repo.resolve() == repo, "TARGET_PATH")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(repo.parent, flags)
    try:
        check_device(cfg, os.fstat(parent).st_dev)
        if create:
            os.mkdir(repo.name, mode=0o700, dir_fd=parent)
        fd = os.open(repo.name, flags, dir_fd=parent)
    finally:
        os.close(parent)
    password = None
    try:
        check_mount(cfg)
        require(os.path.samestat(repo.stat(), os.fstat(fd)), "MOUNT_MISSING")
        check_device(cfg, os.fstat(fd).st_dev)
        if secret is None:
            with diagnostic_field("password_file"):
                pilot.private_file(cfg["password_file"])
                password = os.open(cfg["password_file"], os.O_RDONLY | os.O_NOFOLLOW)
            require(os.path.samestat(os.fstat(password), cfg["password_file"].lstat()), "PASSWORD_CHANGED")
            require(os.read(password, 65536).split(b"\n", 1)[0].strip(), "EMPTY_PASSWORD")
        else:
            password = os.memfd_create("rt4")
            require(os.write(password, secret) == len(secret), "PASSWORD_IO")
        target = f"/proc/self/fd/{fd}"
        binary = restic_binary()

        def restic(*args, json_output=False, cwd=None, foreground=False):
            # No inherited RESTIC_* options, interactive passwords or backend diagnostics.
            cmd = [binary, "--no-cache", "-r", target, "-p", f"/proc/self/fd/{password}",
                   *(["--json"] if json_output else []), *args]
            opts = dict(pass_fds=(fd, password), cwd=cwd,
                        env={"PATH": os.environ["PATH"], "TMPDIR": str(cfg["work"]), "TZ": "UTC"},
                        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if foreground:
                return subprocess.Popen(cmd, **opts, stdout=subprocess.DEVNULL, start_new_session=True)
            result = subprocess.run(cmd, **opts, stdout=subprocess.PIPE)
            require(result.returncode != 12, "WRONG_PASSWORD")
            require(result.returncode == 0, "RESTIC_" + args[0].upper() + "_FAILED")
            if json_output:
                return json.loads(result.stdout)
            return result.stdout

        yield restic, Path(target)
    finally:
        os.close(fd)
        if password is not None:
            os.close(password)


@contextmanager
def repository(cfg):
    """Pin the approved filesystem for every subprocess, even across a lazy unmount."""
    with pinned_repository(cfg) as (restic, target):
        require(json.loads(restic("cat", "config"))["id"] == cfg["repository_id"], "WRONG_REPOSITORY")
        yield restic, target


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


def database_source(cfg):
    """No implicit initialization. Neighbouring databases are separately owned."""
    with archive_db.diagnostics():
        state = cfg["state"]
        if not archive_db.private(state / "db", directory=True):
            return None, 0
        path = archive_db.location(state, cfg["root"])
        info, sides = archive_db.files(path)
        if not info:
            return None, 0
        return path, info.st_size + sides.get("-wal", 0)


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
        database, size = database_source(cfg)
        extra = {}
        permissions = {}
        for name, path in sources.items():
            require(path.resolve(strict=True) == path and (path.is_dir() or path.is_file()), "UNSAFE_ENTRY")
            info = path.stat()
            permissions[name] = (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)
            size += estimate(path, permissions, name) if path.is_dir() else info.st_size
        space(data, cfg, size)
        if database:
            extra["archive_database"] = archive_db.backup(database, data / "db")
            for name, mode in (("db", 0o700), ("db/archive.db", 0o600)):
                permissions[name] = (mode, os.geteuid(), (data / name).stat().st_gid)
        # An independent local copy. No hard links back to a writer, no remote I/O under flock.
        for name, path in sources.items():
            subprocess.run(["cp", "-a", "--reflink=auto", "--", path, data / name],
                           check=True, stderr=subprocess.DEVNULL)
        require(pilot.configuration_file() == (config, raw) and (data / "archive.conf").read_text() == raw
                and pilot.configuration(quiet=True) == values, "CONFIG_CHANGED")
    elapsed = round(monotonic() - start, 3)
    entries = inventory(data)
    require(permissions == {k: (v["mode"], v["uid"], v["gid"]) for k, v in entries.items()}, "STAGING_PERMISSIONS")
    return dict(**extra, point_utc=point, lock_seconds=elapsed, root=str(root), entries=entries,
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
    return sorted((s for s in items if "rt4-degraded" not in s.get("tags", [])),
                  key=lambda s: s["time"], reverse=True)


def index_digest(index):
    """Keep every member and live identity, dropping only publication diagnostics."""
    members = {}
    with ZipFile(index) as zipped:
        for name in zipped.namelist():
            require(name not in members, "DUPLICATE_INDEX_MEMBER")
            if name == "index.json":
                info = json.loads(zipped.read(name), object_pairs_hook=unique_fields)
                info.pop("generated_utc", None)
                for key in ("added", "removed", "modified", "flag_changes", "reused", "scanned",
                            "cached_frame_checks"):
                    info["stats"].pop(key, None)
                members[name] = info
            else:
                with zipped.open(name) as stream:
                    members[name] = file_digest(stream, "sha256").hexdigest()
    return sha256(json.dumps(members, sort_keys=True).encode()).hexdigest()


def content_digest(manifest):
    stable = {key: manifest[key] for key in (
        "application", "python", "packages", "revision", "root", "config", "registry", "effective",
        "overrides", "summary", "index_digest")}
    entries = manifest["entries"].copy()
    entries["index.zip"] = {k: v for k, v in entries["index.zip"].items() if k not in ("sha256", "size")}
    stable["entries"] = entries
    if "archive_database" in manifest:
        stable["archive_database"] = archive_db.image_identity(manifest["archive_database"])
    stable["history"] = {k: v for k, v in manifest["history"].items() if k != "history_seconds"}
    return sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()


def verify_repository(restic, report):
    start = monotonic()
    try:
        restic("check", "--read-data")
    finally:
        report["check_seconds"] = round(monotonic() - start, 3)
    report["verified_utc"] = datetime.now(timezone.utc).isoformat()


def snapshot_manifest(restic, item):
    return json.loads(restic("dump", item["id"], "/manifest.json"), object_pairs_hook=unique_fields)


def matching_manifest(restic, item, content):
    if content not in item.get("tags", []):
        return None
    try:
        previous = snapshot_manifest(restic, item)
        datetime.fromisoformat(previous["point_utc"])
        if content_digest(previous) == content:
            return previous
    except (Failure, ValueError, TypeError, KeyError, AttributeError):
        # A missing or legacy manifest cannot prove coverage. Make a new checked point.
        pass
    return None


def source_matches(cfg, restic, item):
    """Health checks coverage between backups without advancing any recovery clock."""
    previous = snapshot_manifest(restic, item)
    if "index_digest" not in previous:
        return False
    with TemporaryDirectory(dir=cfg["work"]) as temp:
        data = Path(temp)
        current = capture(cfg, data)
        # Compare all source bytes and permissions. History and catalogue verdicts
        # are derived from those inputs and only recomputed by the backup job.
        current.update(index_digest=index_digest(data / "index.zip"),
                       history=previous["history"], summary=previous["summary"])
        return content_digest(current) == content_digest(previous)


def backup(cfg, restic, target, report):
    space(cfg["root"], cfg)
    space(cfg["state"], cfg)
    space(target, cfg)
    with TemporaryDirectory(dir=cfg["work"]) as temp:
        stage = Path(temp)
        data = stage / "data"
        data.mkdir(mode=0o700)
        manifest = capture(cfg, data)
        if "archive_database" in manifest:
            report["archive_database"] = manifest["archive_database"]
        entries = manifest["entries"]
        report["lock_seconds"] = manifest["lock_seconds"]
        # The source locks are closed. Never include SALSA scratch files in the snapshot.
        with TemporaryDirectory(dir=cfg["work"]) as scratch:
            history = verify_history(data, manifest["root"], Path(scratch))
        report.update(history)
        degraded = "history_error" in history
        policy = load_registry(data / "transitions.yaml").digest
        summary = catalogue(data / "index.zip", cfg["root"], entries, policy)
        size = sum(item.get("size", 0) for item in entries.values())
        manifest.update(summary=summary, bytes=size, history=history, index_digest=index_digest(data / "index.zip"))
        (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
        content = content_digest(manifest)
        report.update(bytes=size, **summary)
        if degraded:
            prior = restic("snapshots", "--tag", "rt4-degraded," + content, json_output=True) or []
            if prior and matching_manifest(restic, prior[-1], content):
                verify_repository(restic, report)
                report.update(last_degraded_snapshot=prior[-1]["id"], reused=True, technical_status="OK")
                return
        else:
            previous = snapshots(restic)
            prior = previous and matching_manifest(restic, previous[0], content)
            if prior:
                verify_repository(restic, report)
                item = select_snapshot(restic, None)
                require(item["id"] == previous[0]["id"], "SNAPSHOT_CHANGED")
                report.update(unchanged=True, technical_status="OK", snapshot=item["id"], last_snapshot=item["id"],
                              point_utc=prior["point_utc"], snapshot_utc=item["time"], coverage_utc=manifest["point_utc"])
                return
            report["unchanged"] = False
        space(target, cfg, size)
        run = uuid4().hex
        restic("backup", "--tag", run, "--tag", content, "--host", "rt4", ".", cwd=stage)
        verify_repository(restic, report)
        # A partial backup (including Restic exit 3) is never selected by restore.
        pending, = restic("snapshots", "--tag", run, json_output=True)
        tag = "rt4-degraded" if degraded else "rt4-checked"
        restic("tag", "--add", tag, pending["id"])
        current, = restic("snapshots", "--tag", run, json_output=True)
        require(tag in current["tags"], "RESTIC_TAG_FAILED")
        report["technical_status"] = "OK"
        if degraded:
            report.update(last_degraded_snapshot=current["id"], reused=False)
        else:
            report.update(snapshot=current["id"], last_snapshot=current["id"], point_utc=manifest["point_utc"],
                          snapshot_utc=current["time"], coverage_utc=manifest["point_utc"])


class HistoryProblem(Failure):
    """A logical defect in otherwise safe, captured data."""


def history_check(condition, code):
    if not condition:
        raise HistoryProblem(code)


def history_document(path):
    try:
        doc = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    except FileNotFoundError:
        raise HistoryProblem("HISTORY_INCOMPLETE") from None
    except (ValueError, RecursionError):
        raise HistoryProblem("HISTORY_JSON") from None
    history_check(isinstance(doc, dict), "HISTORY_JSON")
    return doc


def history_time(doc):
    value = doc.get("utc")
    try:
        stamp = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise HistoryProblem("HISTORY_TIME") from None
    history_check(stamp.tzinfo is not None, "HISTORY_TIME")
    return stamp


def history_paths(manifest):
    rows = manifest.get("observations")
    history_check(isinstance(rows, list) and rows, "HISTORY_MANIFEST")
    for row in rows:
        if not isinstance(row, dict):
            continue
        name, dest = row.get("backup"), row.get("destination")
        if isinstance(name, str):
            require(re.fullmatch("[0-9a-f]{32}[.]fits", name), "HISTORY_PATH")
        if isinstance(dest, str):
            path = Path(dest)
            require(not path.is_absolute() and ".." not in path.parts and str(path) == dest
                    and "\x00" not in dest and "\\" not in dest and len(path.parts) >= 3
                    and FITS_NAME.search(path.name), "HISTORY_PATH")
    return rows


def verify_transaction(folder, source_root, scratch, changes, result):
    from .archive_pilot import read_observation

    manifest = history_document(folder / "manifest.json")
    rows = history_paths(manifest)
    outcome = history_document(folder / "outcome.json")
    history_check(folder.name == manifest.get("transaction") == outcome.get("transaction")
                  and outcome.get("outcome") in ("committed", "rolled_back")
                  and manifest.get("root") == source_root, "HISTORY_OUTCOME")
    stamp = history_time(manifest)
    history_time(outcome)
    operation = manifest.get("operation", "replace")
    history_check(operation in ("replace", "normalize-molecule", "restore-molecule"), "HISTORY_MANIFEST")
    restore = manifest.get("restore")
    if operation == "restore-molecule":
        history_check(isinstance(restore, str) and re.fullmatch("[0-9a-f]{32}", restore), "HISTORY_MANIFEST")
    originals, destinations = set(), set()
    for row in rows:
        history_check(isinstance(row, dict), "HISTORY_MANIFEST")
        name, dest = row.get("backup"), row.get("destination")
        history_check(isinstance(name, str) and name[:-5] == row.get("id") and name not in originals
                      and isinstance(dest, str) and dest not in destinations, "HISTORY_MANIFEST")
        originals.add(name)
        destinations.add(dest)
        previous, new = row.get("previous"), row.get("new")
        for product in (previous, new):
            history_check(isinstance(product, dict) and isinstance(product.get("sha256"), str)
                          and SHA256.fullmatch(product["sha256"]), "HISTORY_DIGEST")
            history_check(type(product.get("size_bytes")) is int and product["size_bytes"] > 0
                          and type(product.get("mjd_utc")) in (float, int), "HISTORY_MANIFEST")
        history_check((folder / name).is_file(), "HISTORY_INCOMPLETE")
        fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            old = read_observation(fd, Path(name), scratch / "previous.fits", strict=True)
        finally:
            os.close(fd)
        history_check(not old["reasons"] and all(key in old and old[key] == previous.get(key)
                      for key in ("sha256", "size_bytes", "mjd_utc")), "PREVIOUS_FITS")
        result["history_products"] += 1
        # A rollback verifies the pre-image without advancing the product's head.
        head = new if outcome["outcome"] == "committed" else previous
        changes.setdefault(dest, []).append((stamp, previous["sha256"], head["sha256"],
                                             folder.name, operation, restore, outcome["outcome"]))
    history_check(originals == {p.name for p in folder.glob("*.fits")}, "HISTORY_INCOMPLETE")


def history_head(records):
    """Validate the version sequence independently of where the active FITS is stored."""
    normalizations = {}
    last_time = head = None
    for stamp, previous, current, transaction, operation, restore, outcome in sorted(records, key=lambda row: row[0]):
        if last_time is not None:
            history_check(stamp > last_time and previous == head, "HISTORY_CHAIN")
        if outcome == "committed":
            if operation == "normalize-molecule":
                normalizations[transaction] = (current, previous)
            elif operation == "restore-molecule":
                history_check(restore in normalizations, "HISTORY_INCOMPLETE")
                history_check(normalizations[restore] == (previous, current), "HISTORY_CHAIN")
        last_time, head = stamp, current
    return head


def check_chain(active, records):
    head = history_head(records)
    history_check(active.is_file() and digest(active) == head, "HISTORY_HEAD")


def verify_history(data, source_root, scratch):
    """Both callers first inventory the private tree and reject links and special files."""
    started = monotonic()
    versions = data / "index.zip.versions"
    result = dict(history_status="EMPTY", history_transactions=0, history_products=0)
    changes = {}
    if versions.exists():
        require(versions.is_dir(), "HISTORY_PATH")
        for folder in sorted(versions.iterdir()):
            require(folder.is_dir() and re.fullmatch("[0-9a-f]{32}", folder.name), "HISTORY_ID")
            require(all(p.is_file() for p in folder.iterdir()), "HISTORY_PATH")
            result["history_transactions"] += 1
            try:
                verify_transaction(folder, source_root, scratch, changes, result)
            except HistoryProblem as exc:
                # Continue checking other folders for unsafe paths. Only logical defects
                # qualify for a rescue snapshot. I/O and structural errors propagate.
                if result.get("history_error") in (None, "HISTORY_INCOMPLETE"):
                    result["history_error"] = str(exc)
    if "history_error" not in result:
        try:
            for dest, records in changes.items():
                check_chain(data / "fits" / dest, records)
        except HistoryProblem as exc:
            result["history_error"] = str(exc)
    if "history_error" in result:
        result["history_status"] = "INCOMPLETE" if result["history_error"] == "HISTORY_INCOMPLETE" else "CORRUPT"
    elif changes:
        result["history_status"] = "VALID"
    return dict(result, history_seconds=round(monotonic() - started, 4))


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
    extra = {}
    if "archive_database" in manifest:
        expected = archive_db.image_identity(manifest["archive_database"])
        extra["archive_database"] = archive_db.verify_image(data / "db" / archive_db.NAME, expected)
    else:
        require("db" not in entries, "DB_MANIFEST_MISSING")
    config = data / "archive.conf"
    values = pilot.parse_configuration(config, config.read_text(), manifest["overrides"])
    require(values == manifest["effective"] and str(Path(values["RT4_ARCHIVE_ROOT"]).expanduser()) == manifest["root"]
            and (data / "uv.lock").stat().st_size, "ARCHIVE_CONFIG")
    pilot.listener_for(values)
    history = verify_history(data, manifest["root"], scratch)
    if "history_error" in history:
        raise HistoryProblem(history["history_error"])
    previous = history["history_products"]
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
                **actual, **samples, **history, **extra)


def select_snapshot(restic, selected):
    items = snapshots(restic)
    if selected:
        items = [item for item in items if item["id"] == selected]
    require(items, "NO_CHECKED_SNAPSHOT")
    return items[0]


def restore(cfg, restic, target, selected=None, report=None):
    item = select_snapshot(restic, selected)
    space(cfg["work"], cfg, item["summary"]["total_bytes_processed"] * 2)
    verify_repository(restic, report if report is not None else {})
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
