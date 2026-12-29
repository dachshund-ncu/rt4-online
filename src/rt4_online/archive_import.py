"""Append-only live archive publication. A linked observation is never rolled back."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from time import monotonic
from zipfile import BadZipFile, ZipFile

from .archive import FLAG_FILENAME, SOURCE
from .archive_live import fingerprint, metadata, paths, publication_lock, refresh_lock, refresh_locked
from .archive_matching import stale, writable
from .archive_sources import directories, position, valid_name
from .archive_write import atomic_bytes, directory, read_current
from .datasets import ViewerError
from .operations import events
from .transitions import IDENTIFICATION_POLICY, RegistryError, load_registry, published_registry, valid_sub_cat


LINK_GROUP = 64


def pending_path(index):
    return index.with_name(index.name + ".import-pending")


def inode(fd):
    info = os.fstat(fd)
    return [info.st_dev, info.st_ino]


DIRECTORY = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW


def create_folders(root, groups, created, registry):
    """Make only reviewed, previously absent components relative to pinned parents."""
    occupied = set(directories(root).values())
    base = os.open(root, DIRECTORY)
    try:
        for group in groups.values():
            name, band = group["name"], group["band"]
            if not valid_name(name) or registry.lines[group["line"]].sub_cat != band:
                stale()
            if not group["existing"] and name not in created:
                if position(name) in occupied:
                    stale()
                os.mkdir(name, mode=0o700, dir_fd=base)
                info = os.stat(name, dir_fd=base, follow_symlinks=False)
                created[name] = [info.st_dev, info.st_ino]
                os.fsync(base)
            source = os.open(name, DIRECTORY, dir_fd=base)
            try:
                if inode(source) != (group["parent"] if group["existing"] else created[name]) or not writable(source):
                    stale()
                if str(Path(name) / band) in created:
                    continue
                os.mkdir(band, mode=0o700, dir_fd=source)
                info = os.stat(band, dir_fd=source, follow_symlinks=False)
                created[str(Path(name) / band)] = [info.st_dev, info.st_ino]
                os.fsync(source)
            finally:
                os.close(source)
    finally:
        os.close(base)


def cleanup_empty(root, created):
    """Only remove our own still-empty directories. Never remove a file."""
    for name, expected in reversed(created.items()):
        path = Path(name)
        if (len(path.parts) not in (1, 2) or not SOURCE.fullmatch(path.parts[0])
                or len(path.parts) == 2 and not valid_sub_cat(path.name)):
            raise ValueError("Invalid directory in import journal")
        try:
            fd = os.open(root / path.parent, DIRECTORY)
            try:
                info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
                if [info.st_dev, info.st_ino] == expected:
                    os.rmdir(path.name, dir_fd=fd)
                    os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            # Surviving links and external additions always win.
            continue


def verify_staged(source, row, target=None):
    digest = sha256()
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as staged:
        info = os.fstat(staged.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != row["size_bytes"]:
            stale()
        while block := staged.read(256 * 1024):
            digest.update(block)
            if target is not None:
                target.write(block)
    if digest.hexdigest() != row["sha256"]:
        stale()


def prepare(stack, root, source, row):
    """Anonymous local copies disappear automatically on failure, even after SIGKILL."""
    dest = Path(row["destination"])
    with directory(root, dest.parent) as folder:
        if not writable(folder) or ("created_folder" in row and inode(folder) != row["created_folder"]):
            stale()
        target = os.open(".", os.O_TMPFILE | os.O_WRONLY, 0o600, dir_fd=folder)
        stream = stack.enter_context(os.fdopen(target, "wb"))
        verify_staged(source, row, stream)
        stream.flush()
        os.fsync(target)
        record = {k: row[k] for k in ("destination", "sha256", "id", "dataset")}
        return target, dict(record, folder=inode(folder), file=inode(target))


def link(root, fd, record, committed):
    dest = Path(record["destination"])
    with directory(root, dest.parent) as folder:
        if record["folder"] != inode(folder) or not writable(folder):
            stale()
        # Follow only our own kernel descriptor. linkat never replaces a destination.
        os.link(f"/proc/self/fd/{fd}", dest.name, dst_dir_fd=folder, follow_symlinks=True)
        committed.append(record["id"])
        os.fsync(folder)


def reconcile_lists(root, flags, committed):
    """Keep the original list for every surviving dataset, including partial imports."""
    datasets = {}
    for member in committed:
        datasets.setdefault(Path(member["destination"]).parent, set()).add(member["dataset"])
    expected = {}
    for record in flags:
        dest = Path(record["destination"])
        if dest.name != FLAG_FILENAME:
            raise ValueError("Invalid flag destination in import journal")
        with directory(root, dest.parent) as folder:
            if inode(folder) != record["folder"]:
                raise ValueError("Flag destination changed during import")
            try:
                info = os.stat(FLAG_FILENAME, dir_fd=folder, follow_symlinks=False)
                ours = [info.st_dev, info.st_ino] == record["file"]
            except FileNotFoundError:
                ours = False
            if not ours:
                if dest.parent in datasets:
                    raise ValueError("Imported flag list missing or replaced")
                continue
            raw, _ = read_current(folder)
            if raw is None or sha256(raw).hexdigest() != record["sha256"]:
                raise ValueError("Imported flags changed during publication")
            if dest.parent in datasets:
                for key in datasets[dest.parent]:
                    expected[key] = record
            else:
                # The transaction created this directory and list. No FITS survived here.
                # Never remove a pre-existing, replaced, or externally edited list.
                os.unlink(FLAG_FILENAME, dir_fd=folder)
            os.fsync(folder)
    return expected


def finish(root, index, parent, transaction, committed, flags, registry, *, import_cache=None):
    """Make every surviving link visible in one incrementally built generation."""
    lists = reconcile_lists(root, flags, committed)
    stats = refresh_locked(root, index, parent_fd=parent, registry=registry, import_cache=import_cache)
    with ZipFile(index) as zipped:
        expected = {}
        for record in committed:
            expected.setdefault(record["dataset"], {})[record["destination"]] = record["sha256"]
        for key, files in expected.items():
            entry = json.loads(zipped.read(f"datasets/{key}.json"))
            if key in lists:
                sidecar = entry.get("flag_file", {})
                if (sidecar.get("path") != lists[key]["destination"]
                        or sidecar.get("sha256") != lists[key]["sha256"]):
                    raise ValueError("Imported flag list missing from the live index")
            actual = {row["path"]: row["sha256"] for row in entry["observations"]}
            if not files.items() <= actual.items():
                raise ValueError("Imported observation missing from the eligible live dataset")
    os.fsync(parent)
    pending_path(index).unlink()
    os.fsync(parent)
    events.info("Import indexed transaction=%s committed=%d scanned=%d reused=%d flag_lists=%d",
                transaction, len(committed), stats["scanned"], stats["reused"], len(flags))


def recover_import(root, index, parent):
    """Called under the shared publication lock, including from startup and refresh."""
    try:
        fd = os.open(pending_path(index).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid import journal")
        pending = json.load(stream)
    if pending["root"] != str(root):
        raise ValueError("Import journal root mismatch")
    transaction = pending["transaction"]
    if pending.get("operation") == "replace":
        from .archive_replacement import recover
        recover(root, index, parent, pending)
        return
    registry = published_registry(pending)
    with ZipFile(index) as zipped:
        if published_registry(metadata(zipped, root)) != registry:
            raise RegistryError("Pending import and index use different transition policies.")
    events.warning("Import recovery started transaction=%s", transaction)
    committed = []
    for record in pending["entries"]:
        dest = Path(record["destination"])
        with directory(root, dest.parent) as folder:
            if inode(folder) != record["folder"]:
                raise ValueError("Import directory changed during recovery")
            try:
                info = os.stat(dest.name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if [info.st_dev, info.st_ino] == record["file"]:
                committed.append(record)
                os.fsync(folder)
    finish(root, index, parent, transaction, committed, pending.get("flags", []), registry)
    cleanup_empty(root, pending.get("created", {}))
    linked = {record["id"] for record in committed}
    unlinked = [record["id"] for record in pending["entries"] if record["id"] not in linked]
    unlinked.extend(pending.get("remaining", []))
    events.warning("Import recovered transaction=%s committed=%d unlinked=%d linked_ids=%s unlinked_ids=%s",
                   transaction, len(linked), len(unlinked), sorted(linked), unlinked)


def publish(archive, inventory, entries, selected, staging, transaction, peer, names, approved, sidecars):
    """Require the reviewed generation and the same complete batch at commit."""
    root, index = paths(archive.root, archive.index)
    started = monotonic()
    committed = []
    result = dict(transaction=transaction, committed=committed, failed=[], pending=[])
    journaled = False
    created = {}
    try:
        with refresh_lock(index), publication_lock(root, index, wait=True) as parent:
            registry = inventory.registry
            if fingerprint(index.stat(follow_symlinks=False)) != inventory.version:
                stale()
            if load_registry().digest != registry.digest:
                raise ViewerError("import_stale", "Transition settings changed. Ask the operator to refresh the "
                                  "archive index, then refresh review and confirm the new destinations.", 409)
            reviewed, groups = inventory.classify(entries, names)
            rows = {r["id"]: r for r in reviewed}
            if any(groups.get(key) != group for key, group in approved.items()):
                stale()
            for key in selected:
                row = rows[key]
                if row["status"] != "Ready" and not (
                        row["status"] in ("New source", "New band") and row["group"] in approved
                        and not approved[row["group"]]["blocked"]):
                    stale()
                if approved or len(selected) > LINK_GROUP:
                    # Check even the last group before making the first link permanent.
                    verify_staged(staging / key / rows[key]["path"], rows[key])

            for key, row in sidecars.items():
                verify_staged(staging / key / FLAG_FILENAME, row)

            # One preflight for the complete selection, followed by one index update.
            import_cache = {}
            if refresh_locked(root, index, parent_fd=parent, import_cache=import_cache)["published"]:
                stale()
            policy = dict(transitions=registry.document(), transition_digest=registry.digest,
                          identification_policy=IDENTIFICATION_POLICY)
            if approved:
                create_folders(root, approved, created, registry)
                # A crash during preparation can leave empty directories but no links.
                checkpoint = dict(root=str(root), transaction=transaction, entries=[], remaining=selected,
                                  created=created, **policy)
                atomic_bytes(parent, pending_path(index).name, json.dumps(checkpoint).encode())
                for key in selected:
                    row = rows[key]
                    if "group" in row:
                        row["created_folder"] = created[str(Path(row["destination"]).parent)]
                events.info("Import directories transaction=%s created=%s", transaction, sorted(created))
            # Publish lists first. The journal pins their inodes before any link,
            # so recovery never exposes a partially imported dataset without its exclusions.
            flags = []
            if sidecars:
                with ExitStack() as stack:
                    prepared = []
                    for key, row in sidecars.items():
                        row["created_folder"] = created[str(Path(row["destination"]).parent)]
                        prepared.append(prepare(stack, root, staging / key / FLAG_FILENAME, row))
                    flags = [record for _, record in prepared]
                    checkpoint["flags"] = flags
                    atomic_bytes(parent, pending_path(index).name, json.dumps(checkpoint).encode())
                    journaled = True
                    for fd, record in prepared:
                        try:
                            link(root, fd, record, [])
                        except FileExistsError:
                            result["error"] = "Flag list conflict. The existing flagged_obs.dat was preserved. "
                            raise
            records = []
            for start in range(0, len(selected), LINK_GROUP):
                end = start + LINK_GROUP
                with ExitStack() as stack:
                    prepared = []
                    for key in selected[start:end]:
                        result["failed"] = [key]
                        prepared.append(prepare(stack, root, staging / key / rows[key]["path"], rows[key]))
                    result["failed"] = []
                    records.extend(record for _, record in prepared)
                    # Replace the durable checkpoint before linking any inode in this group.
                    journal = dict(root=str(root), transaction=transaction, entries=records,
                                   remaining=selected[end:], created=created, flags=flags, **policy)
                    atomic_bytes(parent, pending_path(index).name, json.dumps(journal).encode())
                    journaled = True
                    for fd, record in prepared:
                        result["failed"] = [record["id"]]
                        link(root, fd, record, committed)
                    result["failed"] = []
            update = monotonic()
            finish(root, index, parent, transaction, records, flags, registry, import_cache=import_cache)
            result["index_seconds"] = monotonic() - update
            result["flag_lists"] = len(flags)
    except Exception as exc:
        if result["failed"] and result["failed"][0] in committed:
            result["failed"] = []
        result["pending"] = [key for key in selected[len(committed):] if key not in result["failed"]]
        events.warning("Import failed transaction=%s peer=%s committed=%d pending=%d elapsed=%.3fs error=%s",
                       transaction, peer, len(committed), len(result["pending"]), monotonic() - started,
                       type(exc).__name__)
        if not journaled:
            if isinstance(exc, ViewerError):
                raise
            if isinstance(exc, RegistryError):
                events.error("Import blocked by invalid transition configuration. %s", exc)
                raise ViewerError("import_stale", "Ask the operator to check transitions.yaml and refresh the "
                                  "archive index, then refresh review.", 409) from None
            if isinstance(exc, BlockingIOError):
                raise ViewerError("archive_busy", "Archive refresh or import in progress. Retry shortly.", 409) from None
            if not isinstance(exc, (OSError, ValueError, BadZipFile, KeyError)):
                raise
            raise ViewerError("import_failed", "No files linked. Check free space, permissions and filesystem "
                              "support with the operator, then refresh review.", 503) from None
        result["error"] = (result.get("error", "") + "Import incomplete. Linked observations are permanent. "
                           "Reopen Archive for index recovery and check flag lists and remaining files before retrying.")
    finally:
        if created and not journaled:
            cleanup_empty(root, created)
    result["seconds"] = monotonic() - started
    return result
