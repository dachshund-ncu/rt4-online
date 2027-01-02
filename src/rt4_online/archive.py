"""Validate server-approved snapshots from an RT4 dry-run manifest."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat


SOURCE = re.compile(r"[Gg]?([0-9]+(?:\.[0-9]+)?)([+-][0-9]+(?:\.[0-9]+)?)")
SHA256 = re.compile(r"[0-9a-f]{64}")
FLAG_FILENAME = "flagged_obs.dat"
FILENAME_MISMATCH = "Filename label disagrees with OBJECT"
DEFAULT_UPLOAD_FILES = 3000


def upload_file_limit(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 5:
        value = int(value)
    if type(value) is not int or not 1 <= value <= 10000:
        raise ArchiveConfigError("RT4_ARCHIVE_MAX_UPLOAD_FILES must be an integer from 1 through 10000.")
    return value


def band_folder(path):
    return Path(*path.parts[:2])


def band_label(folder):
    """Keep conventional short tabs distinct from other literal subdirectories."""
    return folder[:-5].upper() if folder.endswith("_band") else folder


def catalogue_sources(archive):
    """Order authorized choices by directory and band without inferring any transitions."""
    directories = {}
    unresolved = {}
    for key, choice in archive.items():
        folder, sub_cat = choice.location
        band = band_label(sub_cat) if sub_cat else None
        match = folder and SOURCE.fullmatch(folder)
        if not match:
            unresolved.setdefault(folder or (key,), []).append((band, key))
            continue
        position = Decimal(match[1]), Decimal(match[2]), folder
        directories.setdefault(position, []).append((band, key))

    rows = []
    for (_, _, folder), items in sorted(directories.items()):
        frequencies = {}
        for band, key in items:
            settings = archive[key].summary.frequencies_hz
            if settings:
                frequencies[band] = min(frequencies.get(band, settings[0]), settings[0])
        items.sort(key=lambda item: (item[0] is None, frequencies.get(item[0], float("inf")), item[0]))
        rows.append((folder, items))
    return rows + [(None, items) for items in unresolved.values()]


class ArchiveConfigError(ValueError):
    """The explicitly requested archive cannot be enabled."""


class ArchiveMemberError(ValueError):
    """Safe to show in the viewer. Do not include filesystem paths."""


@dataclass(frozen=True)
class ArchiveFile:
    root: Path
    path: Path
    size_bytes: int
    sha256: str

    @property
    def filename(self):
        return self.path.name

    def _open(self):
        # Resolve each component from its open parent. A renamed directory or
        # symlink swap must never redirect an open to an unverified location.
        flags = os.O_RDONLY | os.O_NOFOLLOW
        directory = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            for part in self.path.parts[:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(self.filename, flags | os.O_NONBLOCK, dir_fd=directory)
            return os.fdopen(fd, "rb")
        finally:
            os.close(directory)

    def verified_bytes(self):
        """Return the checked bytes without reopening the source."""
        try:
            with self._open() as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != self.size_bytes:
                    raise ArchiveMemberError(f"Archive member {self.filename} has changed size or type.")
                data = source.read(self.size_bytes + 1)
        except OSError:
            raise ArchiveMemberError(f"Archive member {self.filename} is missing, unsafe or unreadable.") from None
        if len(data) != self.size_bytes or sha256(data).hexdigest() != self.sha256:
            raise ArchiveMemberError(f"Archive member {self.filename} failed SHA-256 verification.")
        return data


@dataclass(frozen=True)
class ArchiveTransition:
    name: str
    molecule: str
    rest_frequency_hz: int | float
    method: str
    policy: str
    registry_digest: str


@dataclass(frozen=True)
class ArchiveMember(ArchiveFile):
    mjd_utc: float
    differing_label: str | None = None
    transition: ArchiveTransition | None = None
    date_obs: str | None = None

    def stage(self, target):
        target.write_bytes(self.verified_bytes())


@dataclass(frozen=True)
class SourcePosition:
    ra: str | None
    dec: str | None
    frame: str | None
    equinox: str | None


@dataclass(frozen=True)
class ArchiveSummary:
    aliases: tuple[str, ...]
    catalogue_ids: tuple[str, ...]
    coordinates: tuple[tuple[SourcePosition, int], ...]
    molecule: str | None
    frequencies_hz: tuple[int | float, ...]
    telescopes: tuple[str, ...]
    instruments: tuple[str, ...]
    first_utc: str
    recent: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ApprovedDataset:
    source_label: str
    transition_label: str
    display_label: str | None
    members: tuple[ArchiveMember, ...]
    flag_file: ArchiveFile | None
    summary: ArchiveSummary
    excluded_count: int | None = None

    @property
    def count(self):
        return len(self.members)

    @property
    def upload_folder(self):
        folders = {member.path.parent for member in self.members}
        bands = {band_folder(folder) for folder in folders}
        if len(bands) == 1:
            return next(iter(folders)) if len(folders) == 1 else next(iter(bands))

    @cached_property
    def location(self):
        folders, bands = set(), set()
        for member in self.members:
            parts = member.path.parts
            folders.add(parts[0] if len(parts) >= 2 else None)
            bands.add(parts[1] if len(parts) >= 3 else None)
        return (next(iter(folders)) if len(folders) == 1 else None,
                next(iter(bands)) if len(bands) == 1 else None)

    @property
    def collection_key(self):
        folder, band = self.location
        if folder and band:
            return folder, band, self.transition_label

    @cached_property
    def filename_mismatches(self):
        return sum(m.differing_label is not None for m in self.members)

    @cached_property
    def molecule_mismatches(self):
        return sum(m.transition is not None and m.transition.molecule != m.transition.name for m in self.members)

    def filter_summary(self):
        """Bound browser work to aggregate metadata and the latest five records per alias."""
        return dict(count=len(self.members), excluded=self.excluded_count, first=self.members[0].mjd_utc,
                    filename_mismatches=self.filename_mismatches, molecule_mismatches=self.molecule_mismatches,
                    dates=[m.mjd_utc for m in reversed(self.members[-5:])], summary=self.summary)

    @property
    def datasets(self):
        return (self,)


@dataclass(frozen=True)
class ArchiveCollection:
    """One selected union. Keep the approved components for flags and revalidation."""

    source_label: str
    transition_label: str
    datasets: tuple[ApprovedDataset, ...]
    members: tuple[ArchiveMember, ...]


def collection_filters(choices):
    """Single-OBJECT summaries already have their complete rendered article."""
    groups = defaultdict(list)
    for key, choice in choices.items():
        if identity := choice.collection_key:
            groups[identity].append(key)
    return {key: choices[key].filter_summary() for ids in groups.values() if len(ids) > 1 for key in ids}


def select_archive(choices, ids):
    """Resolve all references from the same authorized generation, never from paths supplied by a client."""
    if not ids or len(ids) != len(set(ids)) or any(key not in choices for key in ids):
        return None
    if len(ids) == 1:
        return choices[ids[0]]
    datasets = tuple(choices[key] for key in ids)
    identity = datasets[0].collection_key
    if not identity or any(d.collection_key != identity for d in datasets):
        return None
    folder, _, transition = identity
    members = [member for d in datasets for member in d.members]
    if len({member.path for member in members}) != len(members):
        raise ArchiveMemberError("Overlapping archive references. Open a single alias and check the approvals.")
    members.sort(key=lambda member: (member.mjd_utc, member.path.as_posix()))
    return ArchiveCollection(folder, transition, datasets, tuple(members))


def entry_sha256(entry):
    """Keep the original pilot's canonical JSON, including observation order."""
    try:
        encoded = json.dumps(entry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except ValueError as exc:
        raise ArchiveConfigError(f"Invalid JSON in dataset {entry['dataset_id']}: {exc}") from exc
    return sha256(encoded).hexdigest()


def unique_fields(pairs):
    # JSON's default last-key-wins behaviour could silently discard approvals.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def read_document(path, kind):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            return json.load(stream, object_pairs_hook=unique_fields)
    except (TypeError, OSError, ValueError, RecursionError) as exc:
        raise ArchiveConfigError(f"Cannot read archive {kind} {path}: {exc}") from exc


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def archive_summary(entry, approval):
    """Reduce only the pinned evidence, keeping source positions paired."""
    rows = entry["observations"]

    def cards(row, field="header"):
        value = row.get(field)
        return value if isinstance(value, dict) else {}

    def scalar(value):
        if has_text(value) or type(value) in (float, int):
            return str(value)
        return None

    def timestamp(row):
        iso = cards(row).get("DATE-OBS")
        return iso if has_text(iso) else f'MJD {row["mjd_utc"]}'

    def position(header):
        return SourcePosition(
            scalar(header.get("SRC_RA")), scalar(header.get("SRC_DEC")),
            scalar(header.get("RADESYS")) or scalar(header.get("RADECSYS")),
            scalar(header.get("EQUINOX")),
        )

    def equipment(field, card):
        values = [entry.get(field)]
        values.extend(cards(row, hdu).get(card) for row in rows for hdu in ("header", "primary"))
        return tuple(dict.fromkeys(value for value in values if has_text(value)))

    positions = Counter()
    frequencies = entry.get("rest_frequencies_hz")
    settings = list(frequencies) if isinstance(frequencies, list) else []
    for row in rows:
        header = cards(row)
        # Count each distinct declaration once per observation. Never pair
        # coordinates from separate HDUs or substitute AZ and Z.
        recorded = [position(hdu) for hdu in (header, cards(row, "primary"))
                    if "SRC_RA" in hdu or "SRC_DEC" in hdu]
        positions.update(dict.fromkeys(recorded or [position(header)], 1))
        settings.append(header.get("FREQ"))
    molecule = entry.get("molecule")
    if not has_text(molecule):
        # Only separate an explicit numeric suffix for presentation.
        label, _, suffix = entry["transition"].rpartition(" ")
        molecule = label if label and re.fullmatch(r"\d+(?:\.\d+)?", suffix) else None
    return ArchiveSummary(
        aliases=tuple(approval.get("aliases", ())),
        catalogue_ids=tuple(approval.get("catalogue_ids", ())),
        coordinates=tuple(positions.items()),
        molecule=molecule,
        frequencies_hz=tuple(sorted({hz for hz in settings if type(hz) in (int, float) and hz > 0})),
        telescopes=equipment("telescope", "TELESCOP"),
        instruments=equipment("instrument", "INSTRUME"),
        first_utc=timestamp(rows[0]),
        recent=tuple((timestamp(row), Path(row["path"]).name) for row in reversed(rows[-5:])),
    )


def read_approvals(path):
    document = read_document(path, "approvals")
    if (not isinstance(document, dict) or document.get("schema") != "rt4-archive-approvals-v1"
            or set(document) != {"schema", "approvals"} or not isinstance(document["approvals"], list)
            or not document["approvals"]):
        raise ArchiveConfigError("Expected rt4-archive-approvals-v1 with a nonempty approvals list.")
    approvals = {}
    for number, item in enumerate(document["approvals"], 1):
        if not isinstance(item, dict) or not has_text(item.get("dataset_id")):
            raise ArchiveConfigError(f"Approval {number} requires a dataset_id.")
        key = item["dataset_id"]
        if key in approvals:
            raise ArchiveConfigError(f"Duplicate archive approval for {key}.")
        if item.keys() - {"dataset_id", "entry_sha256", "display_label", "aliases", "catalogue_ids"}:
            raise ArchiveConfigError(f"Unexpected approval fields for {key}.")
        digest = item.get("entry_sha256")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ArchiveConfigError(f"Approval for {key} requires entry_sha256 as 64 lowercase hex digits.")
        if "display_label" in item and not has_text(item["display_label"]):
            raise ArchiveConfigError(f"Approval for {key} requires a nonblank display_label when supplied.")
        for field in ("aliases", "catalogue_ids"):
            values = item.get(field, [])
            if not isinstance(values, list) or not all(map(has_text, values)):
                raise ArchiveConfigError(f"Approval for {key} requires {field} to be a list of nonblank strings.")
        approvals[key] = item
    return approvals


def manifest_entries(path, ids):
    """Resolve just the requested IDs. Unrelated snapshots have no effect."""
    document = read_document(path, "manifest")
    if (not isinstance(document, dict) or document.get("schema") != "rt4-archive-pilot-v1"
            or not isinstance(document.get("datasets"), list)):
        raise ArchiveConfigError("Expected an rt4-archive-pilot-v1 manifest with a datasets list.")
    selected = {}
    for entry in document["datasets"]:
        key = entry.get("dataset_id") if isinstance(entry, dict) else None
        if not isinstance(key, str) or key not in ids:
            continue
        if key in selected:
            raise ArchiveConfigError(f"Ambiguous dataset ID {key} appears multiple times in the manifest.")
        selected[key] = entry
    for key in ids:
        if key not in selected:
            raise ArchiveConfigError(f"Dataset ID {key} is missing from the archive manifest.")
    return selected


def validate_entry(entry, *, live=False):
    """Check fields the viewer consumes, without opening any FITS files."""
    key = entry["dataset_id"]
    rows = entry.get("observations")
    count = entry.get("observation_count")
    if not has_text(entry.get("object")) or not has_text(entry.get("transition")):
        raise ArchiveConfigError(f"Dataset {key} needs an object and transition.")
    if not isinstance(rows, list) or not rows or type(count) is not int or count != len(rows):
        raise ArchiveConfigError(f"Invalid observation_count or observations for dataset {key}.")
    previous = None
    for number, row in enumerate(rows, 1):
        path = row.get("path") if isinstance(row, dict) else None
        if (not isinstance(path, str) or "\\" in path or "\x00" in path
                or any(part in ("", ".", "..") for part in path.split("/"))):
            raise ArchiveConfigError(f"Dataset {key} member {number} requires a relative path inside the archive root.")
        size, digest, mjd = row.get("size_bytes"), row.get("sha256"), row.get("mjd_utc")
        if (type(size) is not int or size <= 0 or not isinstance(digest, str) or not SHA256.fullmatch(digest)
                or type(mjd) not in (int, float) or (isinstance(mjd, float) and not isfinite(mjd))):
            raise ArchiveConfigError(f"Invalid size_bytes, sha256 or mjd_utc for dataset {key} member {number}.")
        if previous is not None and mjd < previous:
            raise ArchiveConfigError(f"Dataset {key} is not in chronological order at member {number}.")
        previous = mjd
    if "flag_file" in entry:
        flag = entry["flag_file"]
        expected = Path(rows[0]["path"]).with_name(FLAG_FILENAME).as_posix()
        allowed = {expected}
        if live:
            folders = {Path(row["path"]).parent for row in rows}
            bands = {Path(*folder.parts[:2]) for folder in folders}
            if len(folders) != 1:
                allowed.clear()
            if len(bands) == 1:
                allowed.add((bands.pop() / FLAG_FILENAME).as_posix())
        if (not isinstance(flag, dict) or not has_text(flag.get("path")) or flag["path"] not in allowed
                or type(flag.get("size_bytes")) is not int or flag["size_bytes"] < 0
                or not isinstance(flag.get("sha256"), str) or not SHA256.fullmatch(flag["sha256"])):
            raise ArchiveConfigError(f"Dataset {key} requires a valid local {FLAG_FILENAME} record.")


def approved_dataset(root, entry, approval, *, excluded_count=None, registry=None):
    def member(row):
        label = row.get("filename_label") if FILENAME_MISMATCH in row.get("warnings", ()) else None
        transition = None
        # Older immutable approvals carry no frequency identification. Keep their original checks.
        if registry is not None or ("identified_transition" in row and "header" in row):
            header = row["header"]
            transition = ArchiveTransition(row["identified_transition"], header["MOLECULE"],
                                           row["rest_frequency_hz"], row["identification_method"],
                                           row["identification_policy"], row["transition_digest"])
            if transition.name != entry["transition"] or transition.rest_frequency_hz != header["FREQ"]:
                raise ArchiveConfigError("Observation disagrees with the archive transition.")
            if registry is not None:
                registry.verify_member(row, Path(row["path"]).parts[1])
        cards = row.get("header")
        date_obs = cards.get("DATE-OBS") if isinstance(cards, dict) else None
        return ArchiveMember(root, Path(row["path"]), row["size_bytes"], row["sha256"], row["mjd_utc"],
                             label, transition, date_obs)

    members = tuple(member(row) for row in entry["observations"])
    flag = entry.get("flag_file")
    sidecar = ArchiveFile(root, Path(flag["path"]), flag["size_bytes"], flag["sha256"]) if flag else None
    return ApprovedDataset(entry["object"], entry["transition"], approval.get("display_label"),
                           members, sidecar, archive_summary(entry, approval), excluded_count if sidecar else 0)


def configured_archive(config):
    if config.get("ARCHIVE_DATASETS") is not None:
        raise ArchiveConfigError("Replace ARCHIVE_DATASETS with an ARCHIVE_APPROVALS file.")
    root, manifest, path = (config.get(key) for key in
                            ("ARCHIVE_ROOT", "ARCHIVE_MANIFEST", "ARCHIVE_APPROVALS"))
    index, enabled = config.get("ARCHIVE_INDEX"), config.get("ARCHIVE_ENABLED")
    enable_all = config.get("ARCHIVE_ENABLE_ALL", False)
    if not isinstance(enable_all, bool):
        raise ArchiveConfigError("ARCHIVE_ENABLE_ALL must be a boolean.")
    if enable_all or index is not None or enabled is not None:
        if manifest is not None or path is not None:
            raise ArchiveConfigError("Live archive options cannot be combined with "
                                     "--archive-manifest or --archive-approvals.")
        if not root or not index or not (enable_all or enabled):
            raise ArchiveConfigError("Live mode requires --archive-root, --archive-index and either "
                                     "--archive-enable ID or --archive-enable-all.")
        from .archive_live import LiveArchive
        return LiveArchive(root, index, enabled, enable_all=enable_all)
    if root is None and manifest is None and path is None:
        return None
    if not root or not manifest or not path:
        raise ArchiveConfigError("Set --archive-root, --archive-manifest and --archive-approvals together.")
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ArchiveConfigError("Archive mode requires no-follow, directory-relative file opens.")
    try:
        root = Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ArchiveConfigError("Archive root must be an existing directory, not a symlink.")
        root = root.resolve(strict=True)
    except (TypeError, OSError, RuntimeError) as exc:
        raise ArchiveConfigError(f"Cannot resolve archive root: {exc}") from exc

    approvals = read_approvals(path)
    entries = manifest_entries(manifest, approvals)
    archive = {}
    for key, approval in approvals.items():
        entry = entries[key]
        validate_entry(entry)
        if entry_sha256(entry) != approval["entry_sha256"]:
            raise ArchiveConfigError(f"Snapshot mismatch for {key}. Review the manifest entry and its approval.")
        archive[key] = approved_dataset(root, entry, approval)
    return archive


def inspect_main(argv=None):
    parser = argparse.ArgumentParser(description="Inspect one candidate snapshot without opening FITS or writing files.")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--full", action="store_true", help="Print the entire entry for review instead of the digest summary")
    args = parser.parse_args(argv)
    try:
        entry = manifest_entries(args.manifest, {args.dataset_id})[args.dataset_id]
        validate_entry(entry)
        if args.full:
            result = entry
        else:
            result = {key: entry[key] for key in ("dataset_id", "object", "transition", "observation_count")}
            result["flag_file"] = entry.get("flag_file")
            result["entry_sha256"] = entry_sha256(entry)
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except ValueError as exc:
        parser.error(str(exc))
