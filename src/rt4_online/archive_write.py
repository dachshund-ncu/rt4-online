"""Publish a Desktop flag list and its live index as one recoverable change."""

from base64 import b64decode, b64encode
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from shutil import copyfileobj
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from .archive import (ArchiveFile, FLAG_FILENAME, SOURCE, approved_dataset,
                      validate_entry)
from .archive_live import (band_folder, fingerprint, inventory_digest, metadata, paths,
                           publication_lock)
from .archive_pilot import dataset_id, walk
from .transitions import load_registry, published_registry, valid_sub_cat
from .datasets import ViewerError
from .flags import MAX_FLAG_BYTES, exclusions


def conflict(message):
    raise ViewerError("flag_conflict", message, 409)


def stale():
    conflict("Archive membership or flags changed. Refresh the live index if needed and reopen the dataset.")


@contextmanager
def directory(root, folder):
    parts = folder.parts
    if (len(parts) < 2 or not SOURCE.fullmatch(parts[0]) or not valid_sub_cat(parts[1])
            or ".." in parts or root.resolve(strict=True) != root):
        raise ValueError("Invalid flag directory")
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_current(fd):
    try:
        source = os.open(FLAG_FILENAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None, 0o600
    with os.fdopen(source, "rb") as stream:
        info = os.fstat(source)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FLAG_BYTES:
            conflict("Unsafe, linked or oversized flagged_obs.dat. Ask the archive operator to check it.")
        return stream.read(MAX_FLAG_BYTES + 1), info.st_mode & 0o777


def atomic_bytes(fd, name, data, mode=0o600):
    tmp = ".rt4-" + uuid4().hex
    target = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(target, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(target, mode)
            os.fsync(target)
        os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass


def journal_path(index):
    return index.with_name(index.name + ".flags-pending")


def recover(root, index, parent):
    """The atomic index rename is the commit point. Undo an earlier sidecar rename."""
    journal = journal_path(index)
    try:
        fd = os.open(journal.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Invalid flag journal")
        pending = json.load(stream)
    if pending["root"] != str(root) or index.is_symlink():
        raise ValueError("Flag journal root mismatch")
    with ZipFile(index) as zipped:
        committed = metadata(zipped, root).get("flag_transaction") == pending["transaction"]
    if not committed:
        if fingerprint(index.stat(follow_symlinks=False)) != pending["index"]:
            raise ValueError("Index changed outside flag publication")
        original = None if pending["original"] is None else b64decode(pending["original"], validate=True)
        with directory(root, Path(pending["folder"])) as band:
            current, _ = read_current(band)
            if current != original:
                if current is None or sha256(current).hexdigest() != pending["new_digest"]:
                    raise ValueError("External flag edit during recovery")
                if original is None:
                    os.unlink(FLAG_FILENAME, dir_fd=band)
                    os.fsync(band)
                else:
                    atomic_bytes(band, FLAG_FILENAME, original, pending["mode"] & 0o777)
    os.fsync(parent)
    journal.unlink()
    os.fsync(parent)


def merged_flags(raw, flags, occurrences):
    """Remove only matching records. Retain all other bytes, including CRLF and blank lines."""
    changed = flags.archived ^ flags.excluded
    names = Counter(flags.original.spectrum(oid).fits_original_fname for oid in changed)
    for name, count in names.items():
        if occurrences[name] != count:
            conflict(f"Ambiguous basename {name}. Desktop flags affect every occurrence. "
                     "Keep this change local or select all matching observations in this dataset.")
    restored = {flags.original.spectrum(oid).fits_original_fname for oid in flags.archived - flags.excluded}
    added = sorted(set(names) - restored)
    lines = raw.split(b"\n")
    result = b"".join(line + (b"\n" if i < len(lines) - 1 else b"")
                      for i, line in enumerate(lines)
                      if line.removesuffix(b"\r").rsplit(b"/", 1)[-1].decode() not in restored)
    if added:
        if result and not result.endswith(b"\n"):
            result += b"\n"
        result += "".join(name + "\n" for name in added).encode()
    parsed = exclusions(BytesIO(result))
    actual = {oid for oid in flags.original.observation_ids if flags.original.spectrum(oid).fits_original_fname in parsed}
    if actual != flags.excluded:
        conflict("These names cannot be represented by a Desktop flag list.")
    return result, parsed


def band_inventory(root, band, folder):
    items, names, lists = [], Counter(), set()
    with directory(root, band) as fd:
        for path, kind, parent in walk(fd, band, strict=True):
            if path.name == FLAG_FILENAME:
                if kind != "auxiliary":
                    conflict("Unsafe flagged_obs.dat. Ask the archive operator to check this band.")
                lists.add(path.parent)
            elif kind == "fits":
                info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                items.append((str(path), fingerprint(info)))
                if folder == band or path.parent == folder:
                    names[path.name] += 1
    if (folder == band and lists - {band}) or (folder != band and band in lists):
        conflict("Conflicting band and nested flag lists. Ask the archive operator to resolve their scope.")
    return inventory_digest(items), names


def stage_index(old, target, info, folder, band, record, parsed, transaction):
    """Only decode and change affected records. Preserve the FITS cache and unrelated entries."""
    changes = {}
    review = json.loads(old.read("review.json"))
    issues = [item for item in review["flag_files"] if item.get("path") != record["path"]]
    for key, summary in info["datasets"].items():
        if summary["band"] != str(band):
            continue
        name = f"datasets/{key}.json"
        entry = json.loads(old.read(name))
        validate_entry(entry, live=True)
        folders = {Path(row["path"]).parent for row in entry["observations"]}
        if folder != band:
            if folder not in folders:
                continue
            if len(folders) != 1:
                conflict("A nested list would split another dataset. Ask the operator to review the band.")
        if entry.get("flag_file", record)["path"] != record["path"]:
            stale()
        entry["flag_file"] = record
        validate_entry(entry, live=True)
        basenames = {Path(row["path"]).name for row in entry["observations"]}
        unmatched = sorted(parsed - basenames)
        if unmatched or basenames <= parsed:
            issues.append({**record, "dataset_id": key, "unmatched": unmatched,
                           "reason": "All observations flagged" if basenames <= parsed else "Unmatched flag names"})
        changes[name] = entry
    review["flag_files"] = issues
    info["stats"]["flag_review_items"] = len(issues)
    info["generated_utc"] = datetime.now(timezone.utc).isoformat()
    info["flag_transaction"] = transaction
    if "auxiliary" in info:
        info["auxiliary"]["flags"][record["path"]] = record["sha256"]
    changes.update({"index.json": info, "review.json": review})
    with target.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=1) as new:
            for name in old.namelist():
                if name in changes:
                    new.writestr(name, json.dumps(changes[name], allow_nan=False, separators=(",", ":")))
                else:
                    with old.open(name) as src, new.open(name, "w") as dest:
                        copyfileobj(src, dest, length=256 * 1024)
        stream.flush()
        os.fsync(stream.fileno())


def flag_folder(source):
    if source.flag_file:
        return source.flag_file.path.parent
    folders = {m.path.parent for m in source.members}
    return next(iter(folders)) if len(folders) == 1 else band_folder(source.members[0].path)


def writable(root, source):
    """Check both the directory and any existing file, even when running as root."""
    try:
        with directory(root, flag_folder(source)) as fd:
            if not os.fstat(fd).st_mode & 0o222 or not os.access(".", os.W_OK, dir_fd=fd):
                return False
            try:
                info = os.stat(FLAG_FILENAME, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return True
            return bool(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_mode & 0o222
                        and os.access(FLAG_FILENAME, os.W_OK, dir_fd=fd, follow_symlinks=False))
    except (ValueError, OSError):
        return False


def publish_flags(archive, flags):
    source = flags.source
    key = dataset_id(source.source_label, source.transition_label)
    if archive.enabled is not None and key not in archive.enabled:
        stale()
    root, index = paths(archive.root, archive.index)
    with publication_lock(root, index) as parent, TemporaryDirectory(dir=index.parent) as temp:
        target = Path(temp) / "generation.zip"
        version = fingerprint(index.stat(follow_symlinks=False))
        with ZipFile(index) as old:
            info = metadata(old, root)
            registry = published_registry(info)
            if (registry.digest != load_registry().digest
                    or key not in info["datasets"] or "inventory" not in info):
                stale()
            entry = json.loads(old.read(f"datasets/{key}.json"))
            validate_entry(entry, live=True)
            current = approved_dataset(root, entry, {})
            if (entry["dataset_id"] != key or current.source_label != source.source_label
                    or current.transition_label != source.transition_label or current.members != source.members
                    or current.flag_file != source.flag_file):
                stale()
            folders = {m.path.parent for m in source.members}
            band = band_folder(source.members[0].path)
            if (any(band_folder(p) != band for p in folders) or info["datasets"][key]["band"] != str(band)
                    or registry.lines[current.transition_label].sub_cat != band.name):
                stale()
            folder = flag_folder(source)
            digest, names = band_inventory(root, band, folder)
            if info["inventory"].get(str(band)) != digest:
                stale()
            with directory(root, folder) as fd:
                raw, mode = read_current(fd)
                identity = os.fstat(fd)
            previous = source.flag_file
            if (raw is None) != (previous is None) or (raw is not None and sha256(raw).hexdigest() != previous.sha256):
                stale()
            result, parsed = merged_flags(raw or b"", flags, names)
            file = ArchiveFile(root, folder / FLAG_FILENAME, len(result), sha256(result).hexdigest())
            record = dict(path=str(file.path), size_bytes=file.size_bytes, sha256=file.sha256)
            transaction = uuid4().hex
            info["flag_parent"] = version
            info["changed_band"] = str(band)
            stage_index(old, target, info, folder, band, record, parsed, transaction)

        pending = dict(transaction=transaction, root=str(root), folder=str(folder), index=version,
                       original=None if raw is None else b64encode(raw).decode(), mode=mode, new_digest=file.sha256)
        journal = journal_path(index)
        if band_inventory(root, band, folder)[0] != digest:
            stale()
        with directory(root, folder) as fd:
            if (not os.path.samestat(identity, os.fstat(fd)) or read_current(fd)[0] != raw
                    or fingerprint(index.stat(follow_symlinks=False)) != version):
                stale()
            atomic_bytes(parent, journal.name, json.dumps(pending).encode())
            try:
                atomic_bytes(fd, FLAG_FILENAME, result, mode)
                os.replace(target, index)
            except Exception:
                target.unlink(missing_ok=True)
                recover(root, index, parent)
                raise
            os.fsync(parent)
            journal.unlink()
            os.fsync(parent)
        return replace(flags, archived=flags.excluded, source=replace(source, flag_file=file))


def save_flags(archive, flags):
    try:
        return publish_flags(archive, flags)
    except ViewerError:
        raise
    except BlockingIOError:
        raise ViewerError("archive_busy", "Archive refresh or flag publication in progress. Try again.", 409) from None
    except (OSError, ValueError, BadZipFile, KeyError, TypeError):
        raise ViewerError("flag_write", "Could not confirm flag publication. Check permissions and the live index, "
                          "then reopen the dataset before retrying.", 503) from None
