"""Desktop flag lists and immutable, session-local archive selections."""

from dataclasses import dataclass, replace
from io import BytesIO
import re
from pathlib import PureWindowsPath

from .archive import ApprovedDataset, ArchiveCollection, FLAG_FILENAME
from .datasets import Dataset, ViewerError

MAX_FLAG_BYTES = 1024 * 1024
FITS_NAME = re.compile(r"\.(fits|fit|fts|fz)(\.(gz|bz2))?$", re.IGNORECASE)


def basename(name):
    return PureWindowsPath(name).name


def exclusions(stream):
    return set(flag_records(stream))


def flag_records(stream):
    """Yield every nonempty Desktop record, including repeated basenames."""
    raw = stream.read(MAX_FLAG_BYTES + 1)
    if len(raw) > MAX_FLAG_BYTES:
        raise ViewerError("flag_too_large", "Flag lists must be at most 1 MiB.", 413)
    try:
        lines = raw.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        raise ViewerError("invalid_flags", "Flag list must contain UTF-8 text.") from None
    for line in lines:
        line = line.removesuffix("\r")
        if any(ord(char) < 32 and char != "\t" for char in line):
            raise ViewerError("invalid_flags", "Flag list contains invalid control characters.")
        if line:
            yield line.rsplit("/", 1)[-1]


def unflagged(items, excluded, key):
    remaining = [item for item in items if key(item) not in excluded]
    if not remaining:
        raise ViewerError("all_excluded", "No FITS observations remain after exclusions.")
    return remaining


def filter_uploads(uploads, flag=None):
    fits = [file for file in uploads if FITS_NAME.search(basename(file.filename))]
    if flag is None:
        return fits, 0
    names = exclusions(flag.stream)
    remaining = unflagged(fits, names, lambda file: basename(file.filename))
    return remaining, len(fits) - len(remaining)


def archive_exclusions(sidecar, reservation):
    if sidecar is None:
        return set()
    if sidecar.size_bytes > MAX_FLAG_BYTES:
        raise ViewerError("flag_too_large", f"{FLAG_FILENAME} exceeds the 1 MiB limit.", 413)
    reservation.resize(memory=40 * sidecar.size_bytes + 64 * 1024)
    try:
        names = exclusions(BytesIO(sidecar.verified_bytes()))
    except ViewerError as exc:
        raise ViewerError(exc.code, f"{FLAG_FILENAME}: {exc}", exc.status) from exc
    reservation.materialized()
    return names


@dataclass(frozen=True)
class ArchiveFlags:
    """Keep excluded spectra available for restoration, outside the science selection."""

    original: Dataset
    archived: frozenset[str]
    excluded: frozenset[str]
    unmatched: int
    source: ApprovedDataset | ArchiveCollection | None = None

    @classmethod
    def from_archive(cls, dataset, source, reservation):
        # A pinned component with no sidecar remains unflagged even when a sibling pins a list.
        by_list = {}
        for part in source.datasets:
            if part.flag_file:
                by_list.setdefault(part.flag_file, []).extend(part.members)
        flagged = set()
        unmatched = 0
        for sidecar, members in by_list.items():
            names = archive_exclusions(sidecar, reservation)
            flagged.update(m.path for m in members if m.filename in names)
            unmatched += len(names.difference(m.filename for m in members))
        ids = frozenset(oid for oid, member in zip(dataset.observation_ids, source.members, strict=True)
                        if member.path in flagged)
        return cls(dataset, ids, ids, unmatched, source)

    @classmethod
    def initial(cls, dataset, names, source=None):
        filenames = [s.fits_original_fname for s in dataset._spectra]
        flagged = frozenset(oid for oid, name in zip(dataset.observation_ids, filenames, strict=True)
                            if name in names)
        return cls(dataset, flagged, flagged, len(names.difference(filenames)), source)

    def edited(self, ids):
        excluded = frozenset(ids)
        if not excluded.issubset(self.original.observation_ids):
            raise ViewerError("unknown_observation", "Unknown observation in flag selection.")
        return replace(self, excluded=excluded)

    def active_dataset(self):
        full = self.original
        if not self.excluded:
            return full
        ids = tuple(unflagged(full.observation_ids, self.excluded, lambda oid: oid))
        spectra = tuple(full.spectrum(oid) for oid in ids)
        return replace(full, observation_ids=ids, _spectra=spectra, export_source_label=spectra[-1].sourcename)
