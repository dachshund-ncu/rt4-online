"""Private, bounded, session-owned reduced FITS batches."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
from hashlib import sha256
from io import BytesIO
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
from zipfile import BadZipFile

from .archive import ArchiveConfigError, DEFAULT_UPLOAD_FILES, FLAG_FILENAME, upload_file_limit
from .archive_import import publish, verify_staged
from .archive_matching import Catalogue, available, identity, stale
from .archive_pilot import read_observation
from . import archive_replacement
from .archive_sources import source_coordinates
from .datasets import ViewerError
from .flags import FITS_NAME, MAX_FLAG_BYTES, flag_records
from .operations import events
from .resources import MiB
from .transitions import IDENTIFICATION_POLICY


FILE_BYTES = 4 * MiB
BATCH_BYTES = 256 * MiB
GLOBAL_BYTES = 1024 * MiB
MAX_BATCHES = 32
MAX_LISTS = 32
RETENTION = 1800


def validate(folder, name, stream, length):
    """Only expose the server's private scratch filename to CFITSIO."""
    if name == FLAG_FILENAME:
        folder.mkdir(mode=0o700)
        raw = stream.read(length + 1)
        if len(raw) != length:
            raise ViewerError("import_length", "Incomplete flag list. Choose the file again.", 400)
        started = monotonic()
        row = dict(path=name, size_bytes=length, sha256=sha256(raw).hexdigest(), reasons=[])
        try:
            records = Counter(flag_records(BytesIO(raw)))
        except ViewerError as exc:
            row["reasons"].append(str(exc))
        else:
            row.update(records=records.total(), sample=[s[:100] for s in list(records)[:3]])
            (folder / name).write_bytes(raw)
        return row, monotonic() - started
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
    if not row["reasons"]:
        row["galactic"] = source_coordinates(row, row["reasons"])
    # A scientifically withheld product still has a private snapshot. Discard
    # malformed uploads for which the reader could not decode a spectrum.
    if "spectral_sha256" not in row:
        path.unlink()
    header = row.get("header", {})
    methods = [header.get(f"CALMETH{i}") for i in (1, 2)]
    if methods == ["NONE", "NONE"]:
        row["calibration"] = "Uncalibrated"
    elif all(method and method != "NONE" for method in methods) and all(
            isinstance(header.get(f"CALCOEF{i}"), (int, float)) for i in (1, 2)):
        row["calibration"] = "Calibrated"
    # Persist the full cards for Inspect. Keep only matching and table fields in memory.
    cards = {key: row.pop(key) for key in ("header", "primary") if key in row}
    (folder / "cards.json").write_text(json.dumps(cards), encoding="utf-8")
    row["header"] = {key: cards["header"][key] for key in ("OBJECT", "MOLECULE", "DATE-OBS", "FREQ", "FREQ1", "FREQ2")
                     if key in cards.get("header", {})}
    return row, monotonic() - started


@dataclass
class Batch:
    path: Path
    touched: float = field(default_factory=monotonic)
    entries: dict = field(default_factory=dict)
    flags: dict = field(default_factory=dict)
    product_checks: dict = field(default_factory=dict, repr=False)
    snapshot_only: set = field(default_factory=set)
    flag_slots: int = 0
    sizes: dict = field(default_factory=dict)
    reserved: int = 0
    transfers: int = 0
    operation: str | None = None
    cancelled: bool = False
    revision: str | None = None
    version: list | None = None
    datasets: dict = field(default_factory=dict)
    targets: dict = field(default_factory=dict)
    progress: tuple = ("Checking archive", 0)
    groups: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)

    @property
    def generation(self):
        # Bind an append/discard decision to this exact private file selection.
        return sha256((self.path.name + "".join(self.sizes)).encode()).hexdigest()

    def verify_products(self, selected):
        # A reviewed live reference going stale needs another review. Staging
        # remains independent, with its own immutable bytes and digest.
        for key in selected:
            if key in self.product_checks and key not in self.snapshot_only and not self.product_checks[key]():
                self.revision = None
                raise ViewerError("product_changed", "Source FITS changed or expired. Refresh review to verify "
                                  "the staged copy or transfer the current product from SSDDR.", 409)

    def idle(self, now):
        return not self.transfers and not self.operation and now - self.touched >= RETENTION


class Imports:
    def __init__(self, archive, resources, max_files=DEFAULT_UPLOAD_FILES, *, replacements=False):
        self.replacements = replacements
        self.max_files = upload_file_limit(max_files)
        self.catalogue = Catalogue(archive, resources, replacements)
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

    def available(self):
        try:
            return available(self.archive, self.archive.snapshot()[0])
        except (OSError, ArchiveConfigError):
            # An unavailable live index must not prevent use of the reducer.
            return False

    def start(self, owner):
        if not self.available():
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
            elif key in batch.entries or key in batch.flags:
                rmtree(batch.path / key)
                batch.reserved -= batch.sizes.pop(key)
                if key in batch.flags:
                    del batch.flags[key]
                    batch.flag_slots -= 1
                else:
                    del batch.entries[key]
                batch.product_checks.pop(key, None)
                batch.revision = None
            else:
                raise ViewerError("import_missing", "File unavailable. Refresh review.", 404)

    def _admit(self, batch, count, length):
        """Reserve a validation slot under the staging lock."""
        if (len(batch.sizes) - batch.flag_slots + count > self.max_files
                or batch.reserved + length > BATCH_BYTES):
            raise ViewerError("import_limit", f"Keep at most {self.max_files} FITS files and 256 MiB. "
                              "Remove files before adding more.", 413)
        if (sum(b.reserved for b in self.batches.values()) + length > GLOBAL_BYTES
                or disk_usage(self.root).free < length + 8 * FILE_BYTES + self.resources.temp_reserve):
            raise ViewerError("import_disk", "Staging storage is full. Free space or try again later.", 503)
        if not self.slots.acquire(blocking=False):
            raise ViewerError("import_busy", "All validation workers are busy. Try again shortly.", 503)

    def transfer(self, owner, products, guard, action, generation):
        """Stage a whole selection or leave the previous batch and its review intact."""
        identifier = self.start(owner)
        with self.exclusive(owner, identifier, "transfer") as batch:
            if batch.sizes and action == "new":
                return dict(pending=batch.generation, observations=len(batch.entries), lists=len(batch.flags))
            if action != "new" and generation != batch.generation:
                raise ViewerError("changed", "The pending import changed. Start the transfer again.", 409)
            replace = action == "replace"
            target = Batch(self.root / ("batch-" + uuid4().hex)) if replace else batch
            sizes = {uuid4().hex: product.identity.st_size for product in products}
            if not all(0 < size <= FILE_BYTES for size in sizes.values()):
                raise ViewerError("import_size", "Each finalized observation must fit within 4 MiB.", 413)
            total = sum(sizes.values())
            with self.lock:
                self._admit(target, len(sizes), total)
                batch.reserved += total
            staged = {}
            accepted = False
            validation = 0
            started = monotonic()
            try:
                if replace:
                    target.path.mkdir(mode=0o700)
                for key, product in zip(sizes, products, strict=True):
                    with self.resources.begin("upload", memory=32 * MiB, temp=sizes[key] + 2 * FILE_BYTES):
                        with product.open() as stream:
                            row, seconds = validate(target.path / key, product.name, stream, sizes[key])
                        row.update(product.provenance)
                        staged[key] = row
                        validation += seconds
                elapsed = monotonic() - started
                if not self.available():
                    raise ViewerError("read_only", "No writable live destination is available.", 403)
                # Recheck the reducer selection under its lock only for the final
                # metadata swap. No file copying or FITS decoding holds that lock.
                with guard(), self.lock:
                    if batch.cancelled:
                        raise ViewerError("cancelled", "Import cancelled.", 409)
                    target.entries, target.sizes = target.entries | staged, target.sizes | sizes
                    target.product_checks.update({key: product.current for key, product in zip(sizes, products, strict=True)})
                    target.revision = None
                    if replace:
                        target.reserved = total
                        self.batches[owner] = target
                    accepted = True
                return dict(batch=target.path.name, staged=len(staged), staging_seconds=elapsed - validation,
                            validation_seconds=validation)
            finally:
                self.slots.release()
                if not accepted:
                    with self.lock:
                        batch.reserved -= total
                    if replace:
                        rmtree(target.path, ignore_errors=True)
                    else:
                        for key in sizes:
                            rmtree(target.path / key, ignore_errors=True)
                elif replace:
                    rmtree(batch.path, ignore_errors=True)

    def upload(self, owner, identifier, name, stream, length):
        flag = name == FLAG_FILENAME
        if flag:
            if length is None or not 0 <= length <= MAX_FLAG_BYTES:
                raise ViewerError("flag_too_large", "Flag lists must be at most 1 MiB.", 413)
        elif length is None or not 0 < length <= FILE_BYTES:
            raise ViewerError("import_size", "Send one nonempty FITS file of at most 4 MiB.", 413)
        key = uuid4().hex
        with self.lock:
            batch = self._get(owner, identifier, transfer=True)
            if flag and batch.flag_slots >= MAX_LISTS:
                raise ViewerError("import_limit", f"Keep at most {MAX_LISTS} flag lists.", 413)
            self._admit(batch, int(not flag), length)
            collection = batch.flags if flag else batch.entries
            if flag:
                batch.flag_slots += 1
            batch.transfers += 1
            batch.sizes[key] = length
            batch.reserved += length
            batch.revision = None
        folder = batch.path / key
        try:
            with self.resources.begin("upload", memory=(80 if flag else 32) * MiB, temp=length + 2 * FILE_BYTES):
                row, duration = validate(folder, name, stream, length)
            with self.lock:
                if batch.cancelled:
                    raise ViewerError("cancelled", "Import cancelled.", 409)
                collection[key] = row
            # A progress hint only. The final review uses one generation for the entire batch.
            valid = not row["reasons"] and (flag or not self.archive.registry.resolve(row["header"]).issues)
            return dict(id=key, validation_seconds=duration, valid=valid)
        finally:
            self.slots.release()
            with self.lock:
                batch.transfers -= 1
                batch.touched = monotonic()
                if key not in collection:
                    if flag:
                        batch.flag_slots -= 1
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
                if batch.cancelled and self.batches.get(owner) is batch:
                    self._discard(owner)

    def detail(self, owner, identifier, key):
        with self.exclusive(owner, identifier, "review") as batch:
            if key not in batch.entries:
                raise ViewerError("import_missing", "File unavailable. Refresh review.", 404)
            cards = json.loads((batch.path / key / "cards.json").read_text(encoding="utf-8"))
            if batch.revision and key in batch.targets:
                inventory = self.catalogue.inventory()
                if batch.version != inventory.version:
                    stale()
                row = batch.entries[key]
                target = inventory.targets[identity(inventory.registry.classify(row))]
                with self.resources.begin("load", memory=32 * MiB, temp=target["size_bytes"] + 2 * FILE_BYTES):
                    cards["comparison"] = archive_replacement.compare(
                        self.archive.root, target, batch.path / key, row)
            return cards

    def duplicates(self, owner, identifier):
        """Preview exact duplicates between upload groups without issuing a review revision."""
        with self.exclusive(owner, identifier, "review") as batch:
            started = monotonic()
            inventory = self.catalogue.inventory()
            counts = Counter(row["sha256"] for row in batch.entries.values() if "sha256" in row)
            duplicates = sum(n for digest, n in counts.items() if n > 1 or ("file", digest) in inventory.matches)
            return dict(duplicates=duplicates, lookup_seconds=monotonic() - started)

    def flag_review(self, batch, rows, groups):
        if not batch.flags:
            return []
        destinations = {row["dataset"] for row in rows if "dataset" in row}
        scopes = {(group["name"], group["band"]) for group in groups.values()}
        possible = len(batch.flags) == len(scopes) == 1 and destinations == groups.keys()
        flags = []
        # Limit the response to matching staged IDs. Never send the full original list.
        for key, item in batch.flags.items():
            entry = dict(item, id=key, matches={}, proposed=None)
            if not item["reasons"]:
                with self.resources.begin("load", memory=80 * MiB):
                    with BytesIO() as stream:
                        verify_staged(batch.path / key / FLAG_FILENAME, item, stream)
                        stream.seek(0)
                        counts = Counter(flag_records(stream))
                    entry["matches"] = {r["id"]: counts[r["path"]] for r in rows
                                        if r["status"] in ("New source", "New band") and r["path"] in counts}
                    del counts
                if possible:
                    entry["proposed"] = next(iter(groups))
                elif not groups and rows:
                    entry["reasons"] = ["Flag list conflict. Only a new source or new band can receive "
                                        "a list. Existing flag files are preserved."]
            flags.append(entry)
        return flags

    def review(self, owner, identifier, peer, names=None):
        with self.exclusive(owner, identifier, "review") as batch:
            if not batch.entries:
                return dict(rows=[], flags=self.flag_review(batch, [], {}), revision=None, lookup_seconds=0)
            started = monotonic()
            names = {} if names is None else names
            inventory, rows, groups = self.catalogue.review(batch.entries, names)
            batch.snapshot_only = {key for key, current in batch.product_checks.items() if not current()}
            batch.groups = groups
            batch.names = names
            batch.revision = uuid4().hex
            batch.version = inventory.version
            batch.targets = {r["id"]: (r["destination"], r["previous_sha256"]) for r in rows
                             if r["status"] == archive_replacement.AVAILABLE}
            batch.datasets = {row["id"]: row["dataset"] for row in rows if row["status"] == "Ready"
                              or row["status"] in ("New source", "New band") and not groups[row["group"]]["blocked"]}
            duration = monotonic() - started
            events.info("Import review transaction=%s peer=%s received=%d counts=%s lookup=%.3fs",
                        batch.revision, peer, len(rows), json.dumps(Counter(r["status"] for r in rows)), duration)
            public = {key: {k: v for k, v in group.items() if k != "parent"} for key, group in groups.items()}
            return dict(rows=rows, groups=public, snapshot_only=sorted(batch.snapshot_only),
                        flags=self.flag_review(batch, rows, groups),
                        identification_policy=IDENTIFICATION_POLICY,
                        revision=batch.revision, transition_digest=inventory.registry.digest, lookup_seconds=duration)

    def progress(self, owner, identifier):
        with self.lock:
            batch = self.batches.get(owner)
            if not batch or batch.path.name != identifier or batch.operation != "publish":
                raise ViewerError("import_missing", "No active publication.", 404)
            stage, count = batch.progress
            return dict(stage=stage, completed=count)

    def finish_selection(self, batch, selected, result, *, keep):
        # A mixed review can complete the other operation without a second upload.
        batch.revision = None
        if not keep or len(selected) == len(batch.entries) and not batch.flags:
            batch.cancelled = True
            return
        with self.lock:
            for key in selected:
                del batch.entries[key]
                batch.product_checks.pop(key, None)
                batch.reserved -= batch.sizes.pop(key)
                rmtree(batch.path / key, ignore_errors=True)
        result["remaining"] = True

    def replace(self, owner, identifier, peer, revision, selected):
        if not self.replacements:
            raise ViewerError("read_only", "Observation replacement is disabled.", 403)
        with self.exclusive(owner, identifier, "publish") as batch:
            if not batch.revision or revision != batch.revision:
                stale()
            if (not isinstance(selected, list) or not selected or not all(isinstance(k, str) for k in selected)
                    or len(set(selected)) != len(selected) or not set(selected) <= batch.targets.keys()):
                raise ViewerError("import_selection", "Select only distinct reviewed replacements.")
            inventory = self.catalogue.current
            if (inventory is None or batch.version != inventory.version or not self.available()):
                stale()
            batch.verify_products(selected)
            batch.progress = ("Checking archive", 0)
            try:
                with self.resources.begin("load", memory=512 * MiB):
                    result = archive_replacement.publish(self.archive, inventory, batch, selected, peer)
            except ViewerError:
                raise
            except BlockingIOError:
                raise ViewerError("archive_busy", "Archive publication busy. Refresh review and retry.", 409) from None
            except (OSError, ValueError, BadZipFile) as exc:
                events.warning("Replacement failed transaction=%s error=%s", revision, type(exc).__name__)
                raise ViewerError("replacement_failed", "Replacement could not finish. Check storage, permissions "
                                  "and recovery status with the operator before retrying.", 503) from None
            finally:
                batch.revision = None
            # A skipped copy of a superseded original must never become an
            # accidental rollback candidate in the rest of this upload.
            previous = {batch.targets[key][1] for key in selected}
            for entry in batch.entries.values():
                if entry.get("sha256") in previous:
                    entry["previous_duplicate"] = True
            self.finish_selection(batch, selected, result, keep=True)
            return result

    def confirm(self, owner, identifier, peer, revision, selected, sources=None, flags=None):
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
            approved = {key: batch.groups[key] for key in keys if key in batch.groups}
            if ({} if sources is None else sources) != {key: group["name"] for key, group in approved.items()}:
                raise ViewerError("source_confirmation", "Confirm each new source or band from this review.")
            flags = {} if flags is None else flags
            if (not isinstance(flags, dict) or flags.keys() != batch.flags.keys()
                    or not all(isinstance(group, str) and group in approved for group in flags.values())
                    or len({(approved[g]["name"], approved[g]["band"]) for g in flags.values()}) != len(flags)
                    or any(row["reasons"] for row in batch.flags.values())):
                raise ViewerError("flag_assignment", "Assign each valid list to a distinct confirmed new source "
                                  "or band. Remove invalid or conflicting lists before importing.")
            sidecars = {}
            for key, group in flags.items():
                target = approved[group]
                sidecars[key] = dict(batch.flags[key], id=key, dataset=group,
                                     destination=str(Path(target["name"]) / target["band"] / FLAG_FILENAME))
            sources = set()
            for item in selected:
                group = approved.get(batch.datasets[item])
                label = batch.entries[item]["header"]["OBJECT"]
                sources.add(group["name"] if group else inventory.locations[label])
            batch.verify_products(selected)
            events.info("Import requested transaction=%s peer=%s selected=%d datasets=%s sources=%s",
                        revision, peer, len(selected), sorted(keys), sorted(sources))
            with self.resources.begin("load", memory=512 * MiB):
                result = publish(self.archive, inventory, batch.entries, selected, batch.path, revision, peer,
                                 batch.names, approved, sidecars)
            events.info("Import transaction=%s peer=%s received=%d imported=%d elapsed=%.3fs",
                        revision, peer, len(batch.entries), len(result["committed"]), result["seconds"])
            if batch.targets and "error" not in result:
                with self.lock:
                    for key in batch.flags:
                        batch.reserved -= batch.sizes.pop(key)
                        rmtree(batch.path / key, ignore_errors=True)
                    batch.flags.clear()
                    batch.flag_slots = 0
            self.finish_selection(batch, selected, result, keep=bool(batch.targets) and "error" not in result)
            return result
