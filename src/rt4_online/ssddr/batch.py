"""Bounded automatic reduction. Mutate the scheduler only under Reviews.lock."""

from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import pickle
from secrets import token_hex
from shutil import rmtree
from tempfile import TemporaryDirectory
from time import monotonic

from .archive import MAX_FITS_BYTES, MAX_REVIEW_BYTES
from .automation import Settings
from .calibration_tables import DESKTOP_BANDS, X_RETIRED, band_for
from .observing import MODES, change_mode
from .rest import check_preparation, requested_policy, saved_policy
from .segmentation import MANIFEST_SHA256, VERSION
from .worker_process import clone_snapshot, worker_failure
from .workspace import POLARIZATIONS, ReviewError, Workspace
from .workspace_storage import Review


@dataclass
class Member:
    identifier: str
    revision: int
    mode: str
    filename: str
    rest_policy: str
    mode_override: bool = False
    status: str = "queued"
    error: str = ""
    warning: str = ""
    timings: dict = field(default_factory=dict)
    directory: Path | None = None
    mode_info: dict | None = None
    issue: dict | None = None
    needs_review: bool = False

    def cancel(self):
        if self.status in ("queued", "running"):
            self.status = "cancelled"
            if self.directory:
                try:
                    (self.directory / "cancel").touch()
                except OSError:
                    # Invalidation under the publication lock remains authoritative.
                    pass

    def payload(self):
        return dict(id=self.identifier, revision=self.revision, status=self.status, mode=self.mode, mode_info=self.mode_info,
                    error=self.error, issue=self.issue, needs_review=self.needs_review, warning=self.warning, timings=self.timings, rest_policy=self.rest_policy)


@dataclass
class Batch:
    owner: str
    identifier: str
    members: list[Member]
    skipped: int
    settings: Settings
    bbcs: tuple
    tables: dict
    queued: float = field(default_factory=monotonic)
    current: Member | None = None
    cursor: int = 0
    cancelling: bool = False
    done: bool = False

    @classmethod
    def create(cls, owner, body, entries, defaults, cache):
        ids = body.get("entries")
        replace = body.get("replace", False)
        slots = body.get("bbcs", list(defaults))
        if (not isinstance(ids, list) or not ids or len(ids) > len(entries) or type(replace) is not bool
                or not isinstance(slots, list) or len(slots) != 2 or
                any(type(slot) is not int or not 1 <= slot <= 4 for slot in slots)):
            raise ReviewError("Check the selected observations and BBC slots.")
        options = body.get("settings", {})
        if not isinstance(options, dict) or options.keys() - Settings.__dataclass_fields__.keys():
            raise ReviewError("Check the automatic reduction settings.")
        settings = Settings(**options)
        policy = requested_policy(body)
        default_mode = body.get("mode", "auto")
        if default_mode not in MODES:
            raise ReviewError("Select Auto, FS or ON/OFF.")
        members = {}
        for record in ids:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                raise ReviewError("Select valid observations.")
            key = record["id"]
            entry = entries.get(key)
            if (not entry or key in members or type(record.get("revision")) is not int
                    or entry.revision != record["revision"] or (entry.metadata and not replace)
                    or (entry.start and entry.start.status in ("queued", "preparing"))):
                raise ReviewError("Observations changed or already contain work. Check the selection.")
            override = entry.mode_override or entry.observing_mode != "auto"
            mode = record.get("mode", entry.observing_mode if override else default_mode)
            if mode not in MODES:
                raise ReviewError("Check the observation mode before reducing.")
            intended = saved_policy(entry.metadata) if entry.metadata else policy
            members[key] = Member(key, entry.revision, mode, entry.filename, intended,
                                  mode_override="mode" in record or entry.mode_override)
        tables = {name: pair for name in DESKTOP_BANDS if (pair := cache.available(name))}
        return cls(owner, body["id"], list(members.values()), len(entries) - len(members), settings, tuple(slots), tables)

    def advance(self, entries):
        while self.cursor < len(self.members):
            item = self.members[self.cursor]
            self.cursor += 1
            entry = entries.get(item.identifier)
            if (item.status == "queued" and entry and entry.owner == self.owner
                    and entry.automatic is item and entry.revision == item.revision):
                self.current = item
                item.status = "running"
                item.timings["queue"] = monotonic() - self.queued
                return entry
            item.cancel()

    def cancel(self):
        if not self.done:
            self.cancelling = True
            for item in self.members:
                item.cancel()

    def valid(self, reviews, original, item):
        return (not reviews.closed and reviews.batches.get(self.owner) is self and self.current is item
                and item.status == "running" and original.owner == self.owner and original.automatic is item
                and reviews.entries.get(item.identifier) is original and original.revision == item.revision)

    def payload(self, entries, since=0):
        counts = Counter(item.status for item in self.members)
        stage = "Waiting for a worker"
        if self.current:
            stage = "Preparing RAW"
            if self.current.directory:
                try:
                    stage = (self.current.directory / "stage").read_text(encoding="utf-8")
                except OSError:
                    pass
        finished = self.cursor - int(self.current is not None)
        # Each finished item travels once. Refreshes can replay from offset zero.
        updates = []
        for item in self.members[since:finished]:
            entry = entries.get(item.identifier)
            updates.append(dict(**item.payload(), entry=entry.outline() if entry else None))
        return dict(id=self.identifier, model=VERSION, manifest=MANIFEST_SHA256, total=len(self.members),
                    review=sum(item.status == "completed" and item.needs_review for item in self.members),
                    completed=counts["completed"], failed=counts["failed"], cancelled=counts["cancelled"],
                    skipped=self.skipped, done=self.done, cancelling=self.cancelling, cursor=finished,
                    current_id=self.current.identifier if self.current else None,
                    current=self.current.filename if self.current else None, stage=stage, updates=updates)

    def workspace(self, metadata, previous, enabled):
        # Replacement keeps explicitly selected BBCs, local tables and (only
        # on request) the saved calibration. No scientific edits are mutated.
        slots = previous.selected_bbcs if previous else self.bbcs
        available = {bbc["slot"] for bbc in metadata["bbcs"]}
        if any(slot not in available for slot in slots):
            raise ReviewError("Select two available BBC slots before automatic reduction.")
        result = Workspace.create(metadata, slots)
        result.polarizations["RHC"].bbc = slots[1]
        policy = self.settings.calibration
        result.automatic_calibration = enabled if policy in ("inherit", "retain") else policy != "none"
        if previous:
            result.tables.update((k, v) for k, v in previous.tables.items() if k in DESKTOP_BANDS and v.band == k)
            if policy == "retain":
                for pol in POLARIZATIONS:
                    row = previous.polarizations[pol]
                    if row.retired_calibration:
                        raise ReviewError(X_RETIRED)
                    result.polarizations[pol].set_calibration(row.factor, row.table, row.calibration_warning,
                                                               row.table_details)
        if result.automatic_calibration:
            for info in metadata["bbcs"]:
                band = band_for(info["rest_mhz"])
                if info["slot"] in slots and band in self.tables:
                    result.tables.setdefault(band, self.tables[band])
        return result

    def run(self, reviews, original, worker, astronomy_dir, ttl):
        item = self.current
        with TemporaryDirectory(dir=reviews.directory, prefix="auto-") as temporary:
            directory = Path(temporary)
            output = directory / "review"
            with reviews.lock:
                if not self.valid(reviews, original, item):
                    return
                item.directory = directory
                clone_snapshot(original.path, directory, ("observation.tar.bz2",))
                previous = original.workspace
                enabled = original.automatic_calibration
                if previous:
                    output.mkdir()
                    clone_snapshot(original.path / "data", output, ("prepared.pickle", "native.npy", "metadata.json"))
            start = monotonic()
            if not previous:
                (directory / "tuning.json").write_text(json.dumps(dict(mode=item.mode, rest_policy=item.rest_policy)))
                (directory / "prepare.json").write_text(json.dumps(astronomy_dir, default=str), encoding="utf-8")
                status = worker.run(directory)
                (directory / "prepare.json").unlink()
                if status:
                    return worker_failure(directory, status, "Could not prepare RAW. Check the server log.")
            item.timings["prepare"] = monotonic() - start
            if sum(path.stat().st_size for path in output.iterdir()) > MAX_REVIEW_BYTES:
                raise ReviewError("This observation exceeds the prepared workspace storage limit.")
            with reviews.lock:
                if not self.valid(reviews, original, item):
                    return
            metadata = json.loads((output / "metadata.json").read_bytes())
            check_preparation(metadata, item.rest_policy, previous)
            if previous:
                metadata = dict(previous.metadata)
                metadata.pop("automation", None)
                if item.mode != original.observing_mode:
                    changed = change_mode(previous, item.mode, discard=True)
                    if changed is not previous and self.settings.calibration == "retain":
                        raise ReviewError("Cannot retain calibration across observing modes.")
                    metadata = dict(changed.metadata)
                    metadata.pop("automation", None)
            metadata["filename"] = original.filename
            metadata.setdefault("observing_mode", item.mode)
            item.mode_info = metadata.get("mode_info")
            workspace = self.workspace(metadata, previous, enabled)
            with (directory / "auto.pickle").open("xb") as stream:
                pickle.dump((workspace, self.settings), stream, protocol=pickle.HIGHEST_PROTOCOL)
            status = worker.run(directory)
            if status:
                diagnostic = directory / "issue.json"
                if diagnostic.exists():
                    item.issue = json.loads(diagnostic.read_bytes())
                elif (directory / "stage").exists():
                    pol = (directory / "stage").read_text().partition(" ")[0]
                    if pol in POLARIZATIONS:
                        item.issue = dict(pol=pol, bbc=workspace.polarizations[pol].bbc)
                return worker_failure(directory, status, "Automatic reduction failed. Check the server log.")
            with (directory / "candidate.pickle").open("rb") as stream:
                workspace, timings = pickle.load(stream)
            notes = []
            for pol, row in workspace.polarizations.items():
                if row.proposals:
                    for i, proposal in enumerate(row.proposals["scans"], 1):
                        if proposal.get("fallback"):
                            notes.append(f"{pol} scan {i} · {proposal['fallback']}")
                    final = row.proposals["final"]
                    if final.get("fallback") or (final.get("proposed") is False and final.get("reason")):
                        notes.append(f"{pol} · {final.get('fallback') or final['reason']}")
            item.warning = " ".join(notes)
            item.timings.update(timings)
            staged = directory / "staged"
            staged.mkdir()
            candidate = Review(item.identifier, self.owner, staged, original.filename, item.mode, enabled,
                               revision=item.revision, automatic=item, mode_override=item.mode_override)
            output.replace(staged / "data")
            (directory / "observation.tar.bz2").replace(staged / "observation.tar.bz2")
            (directory / "result.fits").replace(candidate.result)
            if workspace.export_block or not 0 < candidate.result.stat().st_size <= MAX_FITS_BYTES:
                raise ReviewError("Automatic reduction did not produce a valid FITS.")
            candidate.update(workspace)
            item.needs_review = bool(notes or candidate.metadata["calibration_warnings"] or workspace.grid_warning)
            candidate.download_token(ttl)
            with reviews.lock:
                if not self.valid(reviews, original, item):
                    return
                # One dictionary swap publishes all files and revokes old tokens.
                destination = reviews.directory / f"review-{token_hex(24)}"
                staged.replace(destination)
                candidate.path = destination
                reviews.entries[item.identifier] = candidate
                item.status = "completed"
            rmtree(original.path, ignore_errors=True)
