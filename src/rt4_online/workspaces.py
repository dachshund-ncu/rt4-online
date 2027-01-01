"""Browser workspaces for the single-process viewer."""

from dataclasses import dataclass, field, replace as updated
from threading import Lock
from time import monotonic
from uuid import uuid4

from .api.periodicity import PeriodicityWorkspace
from .api.profile_intervals import ProfileJobs
from .datasets import Dataset, ViewerError
from .flags import ArchiveFlags


@dataclass(frozen=True)
class Revision:
    dataset: Dataset
    revision: str
    periodicity: PeriodicityWorkspace = field(default_factory=PeriodicityWorkspace, compare=False, repr=False)
    flags: ArchiveFlags | None = None
    # Server-only reduction references keyed by viewer observation ID.
    source_products: dict = field(default_factory=dict, compare=False, repr=False)
    profile_jobs: ProfileJobs = field(default_factory=ProfileJobs, compare=False, repr=False)


class Workspaces:
    def __init__(self):
        self._lock = Lock()
        self._entries = {}
        self._saving = set()

    def _expire(self, now, ttl):
        if ttl is None:
            return
        for owner, (revision, touched) in list(self._entries.items()):
            if owner not in self._saving and now - touched >= ttl:
                revision.profile_jobs.retire()
                del self._entries[owner]

    def current(self, owner, ttl):
        with self._lock:
            now = monotonic()
            self._expire(now, ttl)
            entry = self._entries.get(owner)
            if entry is None:
                return None
            self._entries[owner] = entry[0], now
            return entry[0]

    def replace(self, owner, expected, dataset, *, ttl, capacity, flags=None, expected_entry=None, source_products=None):
        with self._lock:
            now = monotonic()
            self._expire(now, ttl)
            entry = self._entries.get(owner)
            actual = entry[0].revision if entry else ""
            if (actual != expected or owner in self._saving
                    or (expected_entry is not None and (not entry or entry[0] is not expected_entry))):
                raise ViewerError("stale_workspace", "The workspace changed or expired. Reload the page and try again.", 409)
            if dataset is None:
                if entry:
                    entry[0].profile_jobs.retire()
                self._entries.pop(owner, None)
                return None
            if entry is None and capacity is not None and len(self._entries) >= capacity:
                raise ViewerError("workspace_limit", "All workspace slots are in use. Close a dataset or try again later.", 503)
            if expected_entry is not None:
                source_products = expected_entry.source_products
            revision = Revision(dataset, uuid4().hex, flags=flags, source_products=source_products or {})
            if entry:
                entry[0].profile_jobs.retire()
            self._entries[owner] = revision, now
            return revision

    def persist_flags(self, owner, revision, save):
        """Reserve just this workspace while publishing. Membership does not change."""
        with self._lock:
            if owner in self._saving or self._entries.get(owner, (None,))[0] is not revision:
                raise ViewerError("stale_workspace", "Workspace changed or busy. Reopen Flags.", 409)
            self._saving.add(owner)
        try:
            flags = save(revision.flags)
            with self._lock:
                self._entries[owner] = updated(revision, flags=flags), monotonic()
            return flags
        finally:
            with self._lock:
                self._saving.remove(owner)
