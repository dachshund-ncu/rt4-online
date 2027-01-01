"""Private on-disk observations and the lifetime of a signed browser workspace."""

from collections import Counter, OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from os import stat_result
from os.path import samestat
from pathlib import Path
import pickle
from secrets import token_hex
from shutil import rmtree
from tempfile import NamedTemporaryFile
from threading import RLock, Timer
from time import monotonic

from .archive import MAX_ARCHIVE_BYTES, MAX_FITS_BYTES, MAX_REVIEW_BYTES
from .calibration_tables import is_x_band
from .workspace import ReviewError, Workspace, transition


MiB = 1024**2
MAX_STATE_BYTES = 4 * MiB
MAX_FIRST_VIEW_BYTES = 4 * MiB
ENTRY_BYTES = MAX_ARCHIVE_BYTES + MAX_REVIEW_BYTES + MAX_STATE_BYTES + MAX_FIRST_VIEW_BYTES + MAX_FITS_BYTES
WORKSPACE_ENTRIES = 256
WORKSPACE_BYTES = 12 * 1024 * MiB
GLOBAL_BYTES = 64 * 1024 * MiB
WORKSPACE_TTL = 60 * 60


@dataclass
class Start:
    mode: str
    rest_policy: str
    queued_at: float = field(default_factory=monotonic)
    started_at: float | None = None
    status: str = "queued"
    error: tuple[str, int] | None = None

    def payload(self):
        wait = None if self.started_at is None else (self.started_at - self.queued_at) * 1000
        return dict(status=self.status, rest_policy=self.rest_policy, queue_wait_ms=wait,
                    error=self.error[0] if self.error else None)


@dataclass
class Review:
    identifier: str
    owner: str
    path: Path
    filename: str
    observing_mode: str
    automatic_calibration: bool
    revision: int = 0
    download: str | None = None
    download_deadline: float = 0
    download_stat: stat_result | None = None
    start: Start | None = None
    metadata: dict = field(default_factory=dict)
    automatic: object | None = None
    mode_override: bool = False

    def invalidate_automatic(self):
        if self.automatic:
            self.automatic.cancel()
            self.automatic = None

    @property
    def workspace(self):
        if self.metadata:
            with (self.path / "state.pickle").open("rb") as stream:
                return pickle.load(stream)

    @property
    def result(self):
        return self.path / "result.fits"

    def update(self, workspace: Workspace):
        # The only writer is this service. Publish the entire state atomically.
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.path, prefix="state-", delete=False) as stream:
                temporary = Path(stream.name)
                pickle.dump(workspace, stream, protocol=pickle.HIGHEST_PROTOCOL)
                if stream.tell() > MAX_STATE_BYTES:
                    raise ReviewError("The saved reduction decisions exceed the observation limit.")
            temporary.replace(self.path / "state.pickle")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        meta = workspace.metadata
        completed = workspace.export_block is None
        previously_final = self.metadata.get("completed") or self.metadata.get("needs_finalization", False)
        self.metadata = dict(
            mode_info=meta.get("mode_info"), grid_warning=workspace.grid_warning,
            rest=meta.get("rest"), source=meta.get("source"), utc=meta.get("utc"), mjd=meta.get("mjd"),
            bbcs=meta.get("bbcs", []), pair_count=len(meta.get("pairs", ())),
            selected_bbc={name: row.bbc for name, row in workspace.polarizations.items()},
            retired_tables={name: is_x_band(workspace.frequency(name)) for name in workspace.polarizations},
            calibration_warnings={name: row.calibration_warning for name, row in workspace.polarizations.items()
                                  if row.calibration_warning is not None},
            stage=workspace.stage, summary=workspace.stage != "Export" and workspace.pol(workspace.stage).summary,
            completed=completed, needs_finalization=previously_final and not completed,
            calibrated=any(row.factor is not None for row in workspace.polarizations.values()),
        )
        if meta.get("mode_info"):
            self.observing_mode = meta["mode_info"]["requested"].replace("_", "-")
        self.automatic_calibration = workspace.automatic_calibration
        self.revision += 1

    def payload(self, workspace=None):
        return {**self.outline(), **(workspace if workspace is not None else self.workspace).payload()}

    def outline(self):
        return dict(id=self.identifier, revision=self.revision, filename=self.filename,
                    observing_mode=self.observing_mode, mode_override=self.mode_override, prepared=bool(self.metadata),
                    export_current=self.download is not None, automatic_calibration=self.automatic_calibration,
                    automatic=self.automatic.payload() if self.automatic else None,
                    job=self.start.payload() if self.start else None, **self.metadata)

    def revoke_product(self):
        self.download = None
        self.download_deadline = 0
        self.download_stat = None
        self.result.unlink(missing_ok=True)

    def downloadable(self, token):
        return bool(token and self.download == token and self.download_deadline > monotonic() and self.result.is_file())

    def matches_download(self):
        try:
            current = self.result.stat()
        except OSError:
            return False
        saved = self.download_stat
        return (saved is not None and samestat(current, saved) and current.st_size == saved.st_size
                and current.st_mtime_ns == saved.st_mtime_ns and current.st_ctime_ns == saved.st_ctime_ns)

    def download_token(self, ttl):
        if self.download is None or self.download_deadline <= monotonic():
            self.download_stat = self.result.stat()
            self.download = token_hex(24)
            self.download_deadline = monotonic() + ttl
        return self.download


class Reviews:
    def __init__(self, directory, ttl=WORKSPACE_TTL, *, max_entries=WORKSPACE_ENTRIES,
                 workspace_bytes=WORKSPACE_BYTES, global_bytes=GLOBAL_BYTES):
        self.directory = directory
        self.ttl = ttl
        self.max_entries = min(max_entries, workspace_bytes // ENTRY_BYTES)
        self.total_entries = global_bytes // ENTRY_BYTES
        self.entries = {}
        self.pending = OrderedDict()
        self.batches = OrderedDict()
        self.lock = RLock()
        self.counts = Counter()
        self.uploads = Counter()
        self.active = Counter()
        self.deadlines = {}
        self.timer = None
        self.closed = False

    def _schedule(self):
        if self.timer is None and self.deadlines and not self.closed:
            delay = max(0, min(self.deadlines.values()) - monotonic())
            self.timer = Timer(delay, self._expire)
            self.timer.daemon = True
            self.timer.start()

    def _touch(self, owner):
        if self.counts[owner]:
            self.deadlines[owner] = monotonic() + self.ttl
            self._schedule()

    def _remove(self, identifier):
        entry = self.entries[identifier]
        entry.invalidate_automatic()
        rmtree(entry.path)
        self.entries.pop(identifier)
        self.pending.pop(identifier, None)
        self.counts[entry.owner] -= 1
        if not self.counts[entry.owner]:
            self.counts.pop(entry.owner)
            self.deadlines.pop(entry.owner, None)
            if (batch := self.batches.get(entry.owner)) and batch.done:
                self.batches.pop(entry.owner)

    def _expire(self):
        with self.lock:
            self.timer = None
            try:
                self._purge()
            finally:
                self._schedule()

    def _purge(self):
        now = monotonic()
        for owner, deadline in tuple(self.deadlines.items()):
            if deadline > now:
                continue
            if (self.active[owner] or self.uploads[owner] or
                    any(self.entries[key].owner == owner for key in self.pending)):
                self._touch(owner)
                continue
            for key, entry in tuple(self.entries.items()):
                if entry.owner == owner:
                    self._remove(key)

    def close(self):
        with self.lock:
            self.closed = True
            for batch in self.batches.values():
                batch.cancel()
            if self.timer is not None:
                self.timer.cancel()

    @contextmanager
    def upload(self, owner):
        with self.lock:
            self._purge()
            admitted = (self.counts[owner] + self.uploads[owner] < self.max_entries and
                        len(self.entries) + sum(self.uploads.values()) < self.total_entries)
            if admitted:
                self.uploads[owner] += 1
        try:
            yield admitted
        finally:
            if admitted:
                with self.lock:
                    self.uploads[owner] -= 1
                    if not self.uploads[owner]:
                        self.uploads.pop(owner)
                    self._touch(owner)

    def publish(self, directory, owner, filename, mode, calibration, *, mode_override=False):
        identifier = token_hex(24)
        path = self.directory / f"review-{identifier}"
        with self.lock:
            directory.replace(path)
            entry = Review(identifier, owner, path, filename, mode, calibration, mode_override=mode_override)
            self.entries[identifier] = entry
            self.counts[owner] += 1
            self._touch(owner)
            return entry.outline()

    def touch(self, owner):
        with self.lock:
            self._purge()
            self._touch(owner)

    @contextmanager
    def workspace(self, owner):
        with self.lock:
            self._purge()
            self._touch(owner)
            yield {key: entry for key, entry in self.entries.items() if entry.owner == owner}

    def product_current(self, owner, identifier, revision, token):
        """Check a staged product without renewing the SSDDR session or its download."""
        with self.lock:
            entry = self.entries.get(identifier)
            return bool(entry and entry.owner == owner and self.deadlines.get(owner, 0) > monotonic()
                        and str(entry.revision) == revision and entry.metadata.get("completed")
                        and entry.downloadable(token) and entry.matches_download())

    def outlines(self, owner):
        with self.workspace(owner) as entries:
            return [entry.outline() for entry in entries.values()]

    @contextmanager
    def current(self, owner, identifier):
        with self.lock:
            self._purge()
            entry = self.entries.get(identifier)
            if entry is not None and entry.owner == owner:
                self._touch(owner)
                yield entry
            else:
                yield None

    @contextmanager
    def hold(self, owner):
        with self.lock:
            self._purge()
            self.active[owner] += 1
        try:
            yield
        finally:
            with self.lock:
                self._release(owner)

    def _release(self, owner):
        self.active[owner] -= 1
        if not self.active[owner]:
            self.active.pop(owner)
        self._touch(owner)

    def reset(self, entry):
        # Called under the same lock as publication. A restarted observation
        # keeps its identifier, so never reuse its earlier revision or Start.
        self.pending.pop(entry.identifier, None)
        entry.invalidate_automatic()
        entry.start = None
        entry.revision += 1
        entry.metadata.clear()
        entry.revoke_product()
        for name in ("first-view.json", "state.pickle"):
            (entry.path / name).unlink(missing_ok=True)
        snapshot = entry.path / "data"
        if snapshot.exists():
            rmtree(snapshot)

    def set_calibration(self, entry, enabled):
        if type(enabled) is not bool:
            raise ReviewError("Choose whether to enable calibration.")
        if not entry.metadata:
            if entry.automatic_calibration != enabled:
                entry.invalidate_automatic()
                entry.automatic_calibration = enabled
                entry.revision += 1
            return
        candidate = entry.workspace
        transition(candidate, {"action": "automatic_calibration", "enabled": enabled})
        self.commit(entry, candidate)

    def disable_calibration(self, owner):
        with self.workspace(owner) as entries:
            for item in entries.values():
                if item.automatic_calibration or item.metadata.get("calibrated"):
                    self.set_calibration(item, False)
            return [item.outline() for item in entries.values()]

    def commit(self, entry, workspace, previous=None):
        if previous is None:
            previous = entry.workspace
        if workspace != previous:
            entry.invalidate_automatic()
            changed = (workspace.export_signature() != previous.export_signature()
                       or workspace.metadata.get("observing_mode") != previous.metadata.get("observing_mode"))
            entry.update(workspace)
            if changed:
                entry.revoke_product()
            (entry.path / "first-view.json").unlink(missing_ok=True)
