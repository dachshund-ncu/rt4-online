"""Private, bounded, session-owned reduced FITS batches."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import json
import os
from pathlib import Path
import re
from shutil import disk_usage, rmtree
import stat
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock, Timer
from time import monotonic
from uuid import uuid4

from .archive import ArchiveConfigError, DEFAULT_UPLOAD_FILES, upload_file_limit
from .archive_import import publish
from .archive_matching import Catalogue, available, stale
from .archive_pilot import read_observation
from .datasets import ViewerError
from .flags import FITS_NAME
from .operations import events
from .resources import MiB


FILE_BYTES = 4 * MiB
BATCH_BYTES = 256 * MiB
GLOBAL_BYTES = 1024 * MiB
MAX_BATCHES = 32
RETENTION = 1800


def validate(folder, name, stream, length):
    """Only expose the server's private scratch filename to CFITSIO."""
    if (not name.isprintable() or name.startswith(".") or name != name.strip()
            or any(c in name for c in "/\\:") or len(name.encode()) > 255 or not FITS_NAME.search(name)):
        raise ViewerError("filename", "Choose a FITS file with a plain, visible basename and no path components.")
    folder.mkdir(mode=0o700)
    path = folder / name
    with path.open("xb") as target:
        while block := stream.read(256 * 1024):
            if target.tell() + len(block) > length:
                raise ViewerError("import_length", "File exceeds its declared length.", 413)
            target.write(block)
        if target.tell() != length:
            raise ViewerError("import_length", "Incomplete upload. Choose the file again.", 400)
    started = monotonic()
    with TemporaryDirectory(dir=folder) as temp:
        fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            row = read_observation(fd, Path(name), Path(temp) / "spectrum.fits", strict=True,
                                   upload_limit=FILE_BYTES)
        finally:
            os.close(fd)
    if len(json.dumps(row)) > 24000:
        row = dict(path=name, size_bytes=length, sha256=row["sha256"],
                   reasons=["Excessive FITS metadata. Check the header."])
    if row["reasons"]:
        path.unlink()
    # Persist the full cards for Inspect. Keep only matching and table fields in memory.
    cards = {key: row.pop(key) for key in ("header", "primary") if key in row}
    (folder / "cards.json").write_text(json.dumps(cards), encoding="utf-8")
    row["header"] = {key: cards["header"][key] for key in ("OBJECT", "MOLECULE", "DATE-OBS")
                     if key in cards.get("header", {})}
    return row, monotonic() - started


@dataclass
class Batch:
    path: Path
    touched: float = field(default_factory=monotonic)
    entries: dict = field(default_factory=dict)
    sizes: dict = field(default_factory=dict)
    reserved: int = 0
    transfers: int = 0
    operation: str | None = None
    cancelled: bool = False
    revision: str | None = None
    version: list | None = None
    datasets: dict = field(default_factory=dict)

    def idle(self, now):
        return not self.transfers and not self.operation and now - self.touched >= RETENTION


class Imports:
    def __init__(self, archive, resources, max_files=DEFAULT_UPLOAD_FILES):
        self.max_files = upload_file_limit(max_files)
        self.catalogue = Catalogue(archive, resources)
        self.archive = archive
        self.resources = resources
        self.root = archive.index.with_name(archive.index.name + ".imports")
        if archive.root.is_relative_to(self.root):
            raise ArchiveConfigError("Staging storage cannot contain the live archive.")
        self.lock = Lock()
        self.slots = BoundedSemaphore(4)
        self.batches = {}
        self.timer = None
        self.lease = None
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            info = self.root.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ArchiveConfigError("Use private operator-owned archive staging storage.")
            self.lease = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for path in self.root.iterdir():
                if re.fullmatch("batch-[0-9a-f]{32}", path.name):
                    rmtree(path)
        except OSError as exc:
            if self.lease is not None:
                os.close(self.lease)
            raise ArchiveConfigError("Cannot acquire private archive staging storage.") from exc

    def _discard(self, owner):
        batch = self.batches[owner]
        batch.cancelled = True
        if not batch.transfers and not batch.operation:
            try:
                rmtree(batch.path)
            except OSError as exc:
                # A cleanup error must not turn a completed publication into a retry.
                events.warning("Import cleanup deferred error=%s", type(exc).__name__)
                return
            del self.batches[owner]

    def _schedule(self):
        if self.batches and self.timer is None and self.lease is not None:
            self.timer = Timer(60, self.expire)
            self.timer.daemon = True
            self.timer.start()

    def expire(self):
        with self.lock:
            self.timer = None
            for owner, batch in list(self.batches.items()):
                if batch.cancelled or batch.idle(monotonic()):
                    self._discard(owner)
            self._schedule()

    def close(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            for owner in list(self.batches):
                self._discard(owner)
            if self.lease is not None:
                os.close(self.lease)
                self.lease = None

    def start(self, owner):
        if not available(self.archive, self.archive.snapshot()[0]):
            raise ViewerError("read_only", "No writable live destination is available.", 403)
        with self.lock:
            current = self.batches.get(owner)
            if current and current.idle(monotonic()):
                self._discard(owner)
            if owner in self.batches:
                self._get(owner, self.batches[owner].path.name)
            else:
                if len(self.batches) >= MAX_BATCHES:
                    raise ViewerError("import_capacity", "All staging workspaces are occupied. Try again later.", 503)
                path = self.root / ("batch-" + uuid4().hex)
                path.mkdir(mode=0o700)
                self.batches[owner] = Batch(path)
                self._schedule()
            return self.batches[owner].path.name

    def _get(self, owner, identifier, *, transfer=False, cancel=False):
        batch = self.batches.get(owner)
        if batch and batch.idle(monotonic()):
            self._discard(owner)
        if not batch or batch.cancelled or batch.path.name != identifier:
            raise ViewerError("import_expired", "Import workspace unavailable or expired. Start a new import.", 404)
        if (batch.operation and not (cancel and batch.operation == "review")) or (
                batch.transfers and not (cancel or transfer)):
            raise ViewerError("import_busy", "Wait for the current import operation to finish.", 409)
        batch.touched = monotonic()
        return batch

    def remove(self, owner, identifier, key=None):
        with self.lock:
            batch = self._get(owner, identifier, cancel=key is None)
            if key is None:
                self._discard(owner)
            elif key in batch.entries:
                rmtree(batch.path / key)
                batch.reserved -= batch.sizes.pop(key)
                del batch.entries[key]
                batch.revision = None
            else:
                raise ViewerError("import_missing", "File unavailable. Refresh review.", 404)

    def upload(self, owner, identifier, name, stream, length):
        if length is None or not 0 < length <= FILE_BYTES:
            raise ViewerError("import_size", "Send one nonempty FITS file of at most 4 MiB.", 413)
        key = uuid4().hex
        with self.lock:
            batch = self._get(owner, identifier, transfer=True)
            if len(batch.sizes) >= self.max_files or batch.reserved + length > BATCH_BYTES:
                raise ViewerError("import_limit", f"Keep at most {self.max_files} files and 256 MiB. "
                                  "Remove files before adding more.", 413)
            if (sum(b.reserved for b in self.batches.values()) + length > GLOBAL_BYTES
                    or disk_usage(self.root).free < length + 8 * FILE_BYTES + self.resources.temp_reserve):
                raise ViewerError("import_disk", "Staging storage is full. Free space or try again later.", 503)
            if not self.slots.acquire(blocking=False):
                raise ViewerError("import_busy", "All validation workers are busy. Try again shortly.", 503)
            batch.transfers += 1
            batch.sizes[key] = length
            batch.reserved += length
            batch.revision = None
        folder = batch.path / key
        try:
            with self.resources.begin("upload", memory=32 * MiB, temp=length + 2 * FILE_BYTES):
                row, duration = validate(folder, name, stream, length)
            with self.lock:
                if batch.cancelled:
                    raise ViewerError("cancelled", "Import cancelled.", 409)
                batch.entries[key] = row
            return dict(id=key, validation_seconds=duration, valid=not row["reasons"])
        finally:
            self.slots.release()
            with self.lock:
                batch.transfers -= 1
                batch.touched = monotonic()
                if key not in batch.entries:
                    batch.reserved -= batch.sizes.pop(key)
                    if folder.exists():
                        rmtree(folder)
                if batch.cancelled:
                    self._discard(owner)

    @contextmanager
    def exclusive(self, owner, identifier, operation):
        with self.lock:
            batch = self._get(owner, identifier)
            batch.operation = operation
        try:
            yield batch
        finally:
            with self.lock:
                batch.operation = None
                batch.touched = monotonic()
                if batch.cancelled:
                    self._discard(owner)

    def detail(self, owner, identifier, key):
        with self.lock:
            batch = self._get(owner, identifier)
            if key not in batch.entries:
                raise ViewerError("import_missing", "File unavailable. Refresh review.", 404)
            return json.loads((batch.path / key / "cards.json").read_text(encoding="utf-8"))

    def duplicates(self, owner, identifier):
        """Preview exact duplicates between upload groups without issuing a review revision."""
        with self.exclusive(owner, identifier, "review") as batch:
            started = monotonic()
            inventory = self.catalogue.inventory()
            counts = Counter(row["sha256"] for row in batch.entries.values() if "sha256" in row)
            duplicates = sum(n for digest, n in counts.items() if n > 1 or ("file", digest) in inventory.matches)
            return dict(duplicates=duplicates, lookup_seconds=monotonic() - started)

    def review(self, owner, identifier, peer):
        with self.exclusive(owner, identifier, "review") as batch:
            if not batch.entries:
                return dict(rows=[], revision=None, lookup_seconds=0)
            started = monotonic()
            inventory, rows = self.catalogue.review(batch.entries)
            batch.revision = uuid4().hex
            batch.version = inventory.version
            batch.datasets = {row["id"]: row["dataset"] for row in rows if row["status"] == "Ready"}
            duration = monotonic() - started
            events.info("Import review transaction=%s peer=%s received=%d counts=%s lookup=%.3fs",
                        batch.revision, peer, len(rows), json.dumps(Counter(r["status"] for r in rows)), duration)
            return dict(rows=rows, revision=batch.revision, lookup_seconds=duration)

    def confirm(self, owner, identifier, peer, revision, selected):
        with self.exclusive(owner, identifier, "publish") as batch:
            if not batch.revision or revision != batch.revision:
                stale()
            if (not isinstance(selected, list) or not selected or not all(isinstance(k, str) for k in selected)
                    or len(set(selected)) != len(selected) or not set(selected) <= batch.datasets.keys()):
                raise ViewerError("import_selection", "Select only distinct Ready entries from this review.")
            inventory = self.catalogue.current
            if (inventory is None or batch.version != inventory.version
                    or not available(self.archive, self.archive.snapshot()[0])):
                stale()
            keys = {batch.datasets[key] for key in selected}
            events.info("Import requested transaction=%s peer=%s selected=%d datasets=%s sources=%s",
                        revision, peer, len(selected), sorted(keys),
                        sorted({inventory.folders[key].parts[0] for key in keys}))
            with self.resources.begin("load", memory=512 * MiB):
                result = publish(self.archive, inventory, batch.entries, selected, batch.path, revision, peer)
            events.info("Import transaction=%s peer=%s received=%d imported=%d elapsed=%.3fs",
                        revision, peer, len(batch.entries), len(result["committed"]), result["seconds"])
            batch.cancelled = True
            return result
