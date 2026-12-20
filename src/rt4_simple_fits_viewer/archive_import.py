"""Append-only live archive publication. A linked observation is never rolled back."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from time import monotonic
from zipfile import BadZipFile, ZipFile

from .archive_live import fingerprint, paths, publication_lock, refresh_lock, refresh_locked
from .archive_matching import stale, writable
from .archive_write import atomic_bytes, directory
from .datasets import ViewerError
from .operations import events


LINK_GROUP = 64


def pending_path(index):
    return index.with_name(index.name + ".import-pending")


def inode(fd):
    info = os.fstat(fd)
    return [info.st_dev, info.st_ino]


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
        if not writable(folder):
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


def finish(root, index, parent, transaction, committed):
    """Make every surviving link visible in one incrementally built generation."""
    stats = refresh_locked(root, index, parent_fd=parent)
    with ZipFile(index) as zipped:
        expected = {}
        for record in committed:
            expected.setdefault(record["dataset"], {})[record["destination"]] = record["sha256"]
        for key, files in expected.items():
            entry = json.loads(zipped.read(f"datasets/{key}.json"))
            actual = {row["path"]: row["sha256"] for row in entry["observations"]}
            if not files.items() <= actual.items():
                raise ValueError("Imported observation missing from the eligible live dataset")
    os.fsync(parent)
    pending_path(index).unlink()
    os.fsync(parent)
    events.info("Import indexed transaction=%s committed=%d scanned=%d reused=%d",
                transaction, len(committed), stats["scanned"], stats["reused"])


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
    finish(root, index, parent, transaction, committed)
    linked = {record["id"] for record in committed}
    unlinked = [record["id"] for record in pending["entries"] if record["id"] not in linked]
    unlinked.extend(pending.get("remaining", []))
    events.warning("Import recovered transaction=%s committed=%d unlinked=%d linked_ids=%s unlinked_ids=%s",
                   transaction, len(linked), len(unlinked), sorted(linked), unlinked)


def publish(archive, inventory, entries, selected, staging, transaction, peer):
    """Require the reviewed generation and the same complete batch at commit."""
    root, index = paths(archive.root, archive.index)
    started = monotonic()
    committed = []
    result = dict(transaction=transaction, committed=committed, failed=[], pending=[])
    journaled = False
    try:
        with refresh_lock(index), publication_lock(root, index, wait=True) as parent:
            if fingerprint(index.stat(follow_symlinks=False)) != inventory.version:
                stale()
            rows = {r["id"]: r for r in inventory.classify(entries)}
            for key in selected:
                if rows[key]["status"] != "Ready":
                    stale()
                if len(selected) > LINK_GROUP:
                    # Check even the last group before making the first link permanent.
                    verify_staged(staging / key / rows[key]["path"], rows[key])

            # One preflight for the complete selection, followed by one index update.
            if refresh_locked(root, index, parent_fd=parent)["published"]:
                stale()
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
                    journal = dict(root=str(root), transaction=transaction, entries=records, remaining=selected[end:])
                    atomic_bytes(parent, pending_path(index).name, json.dumps(journal).encode())
                    journaled = True
                    for fd, record in prepared:
                        result["failed"] = [record["id"]]
                        link(root, fd, record, committed)
                    result["failed"] = []
            update = monotonic()
            finish(root, index, parent, transaction, records)
            result["index_seconds"] = monotonic() - update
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
            if isinstance(exc, BlockingIOError):
                raise ViewerError("archive_busy", "Archive refresh or import in progress. Retry shortly.", 409) from None
            if not isinstance(exc, (OSError, ValueError, BadZipFile, KeyError)):
                raise
            raise ViewerError("import_failed", "No files linked. Check free space, permissions and filesystem "
                              "support with the operator, then refresh review.", 503) from None
        result.update(error="Import incomplete. Linked files are permanent. Reopen Archive for index recovery "
                            "and review the remaining files before retrying.")
    result["seconds"] = monotonic() - started
    return result
