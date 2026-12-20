"""Review reduced observations against one immutable live generation."""

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from threading import Lock
from zipfile import ZipFile

from .archive import FLAG_FILENAME, band_label, has_text
from .archive_live import band_folder, fingerprint, metadata
from .archive_pilot import dataset_id
from .archive_sources import History, alias, new_groups
from .archive_write import directory, read_current
from .datasets import ViewerError
from .flags import exclusions
from .transitions import published_registry


def identity(row):
    header = row.get("header", {})
    source, line = header.get("OBJECT"), header.get("MOLECULE")
    if has_text(source) and has_text(line) and "mjd_utc" in row:
        return source, line, row["mjd_utc"]


def destination(source):
    folders = {member.path.parent for member in source.members}
    bands = {band_folder(folder) for folder in folders}
    if len(bands) != 1:
        return None
    return next(iter(folders)) if len(folders) == 1 else next(iter(bands))


def writable(fd):
    return bool(os.fstat(fd).st_mode & 0o222 and os.access(".", os.W_OK | os.X_OK, dir_fd=fd))


def available(archive, choices):
    if not hasattr(os, "O_TMPFILE") or not Path("/proc/self/fd").is_dir():
        return False
    if not archive.root.stat().st_mode & 0o222 or not os.access(archive.root, os.W_OK):
        return False
    if not choices and archive.enabled is None:
        return True
    for source in choices.values():
        folder = destination(source)
        if folder:
            try:
                with directory(archive.root, folder) as fd:
                    if writable(fd):
                        return True
            except (OSError, ValueError):
                continue
    return False


def stale():
    raise ViewerError("import_stale", "The live archive changed. Refresh the review before confirming again.", 409)


def evidence(row):
    """The namespaces keep file and spectral digests independent."""
    return (("file", row.get("sha256")), ("destination", row.get("destination")),
            ("time", identity(row)), ("spectrum", row.get("spectral_sha256")))


class Inventory:
    """One representative per key, including flagged members and rejected rows."""

    def __init__(self, archive, choices, version, zipped):
        self.version = version
        self.folders = {key: destination(source) for key, source in choices.items()}
        self.ambiguous = set()
        self.withheld = {}
        self.root = archive.root
        self.matches = {}
        self.legacy = False
        info = metadata(zipped, archive.root)
        self.registry = published_registry(info)
        self.shared = {(choices[key].source_label, band_folder(folder))
                       for key, folder in self.folders.items() if folder}
        self.flags = info.get("auxiliary", {}).get("flags", {})
        enabled_pairs = {(s.source_label, s.transition_label) for s in choices.values()}
        self.creation = archive.enabled is None
        self.history = History(archive.index, choices, self.registry) if self.creation else None
        self.locations = {}
        self.aliases = {alias(value) for source in choices.values()
                        for value in (*source.summary.aliases, *source.summary.catalogue_ids, source.display_label)
                        if has_text(value)}
        self.enabled_labels = {source.source_label for source in choices.values()}
        for name, item in json.loads(zipped.read("cache.json")).items():
            row = item["row"]
            label = row.get("header", {}).get("OBJECT")
            if has_text(label):
                location = name.partition("/")[0]
                self.aliases.add(alias(label))
                if self.locations.setdefault(label, location) != location:
                    self.ambiguous.add(label)
            key = identity(row)
            enabled = key and key[:2] in enabled_pairs
            if key and not enabled:
                issues = list(self.registry.issues(row["header"], name.split("/", 2)[1]))
                self.withheld.setdefault(key[:2], issues or row["reasons"])
            if key and "spectral_sha256" not in row:
                self.legacy = True
            reference = name if enabled else "another indexed file"
            self.matches["destination", name] = reference
            for kind, value in evidence(row):
                if value is not None:
                    self.matches.setdefault((kind, value), reference)

    def inspect_folder(self, folder, requested):
        names = set()
        for scope in {folder, band_folder(folder)}:
            with directory(self.root, scope) as fd:
                if scope == folder and not writable(fd):
                    raise ValueError("Read-only destination")
                raw, _ = read_current(fd)
                digest = None if raw is None else sha256(raw).hexdigest()
                if digest != self.flags.get(str(scope / FLAG_FILENAME)):
                    raise ValueError("Flag list changed")
                if raw:
                    names.update(requested.intersection(exclusions(BytesIO(raw))))
        return names

    def propose(self, row, scopes, requested):
        key_fields = identity(row)
        reviewable = all(reason in ("Filename label disagrees with OBJECT", "Unresolved OBJECT")
                         for reason in row["reasons"])
        if key_fields:
            issues = list(self.registry.issues(row["header"]))
            if issues:
                row["reasons"].extend(issues)
                reviewable = reviewable and key_fields[1] not in self.registry.lines
        if row["reasons"]:
            return "Requires review" if reviewable else "Invalid"
        if not key_fields:
            row["reasons"].append("Missing validated source, transition or UTC MJD.")
            return "Invalid"
        label, line, _ = key_fields
        key = dataset_id(label, line)
        if label in self.ambiguous:
            row["reasons"].append("OBJECT appears in multiple source directories.")
            return "Ambiguous"
        band = self.registry.lines[line].sub_cat
        if key not in self.folders:
            if (not self.creation or (label, line) in self.withheld
                    or label in self.locations and label not in self.enabled_labels):
                row["reasons"].extend(self.withheld.get((label, line)) or [
                    "No eligible live dataset for this exact OBJECT and transition. Check catalogue access and flags."])
                return "Requires review"
            row["dataset"] = key
            # A different verified transition may already occupy this source and band.
            folder = Path(self.locations[label]) / band if label in self.locations else None
            if (label, folder) not in self.shared:
                return "New source"
            row["warnings"].append("First observation of this transition in the existing source and band.")
        else:
            folder = self.folders[key]
        if not folder:
            row["reasons"].append("No unique verified band directory.")
            return "Ambiguous"
        if folder.parts[1] != band:
            row["reasons"].append(f"Incorrect archive subdirectory. Expected {band}.")
            return "Requires review"
        row.update(dataset=key, band=band_label(band), destination=str(folder / row["path"]))
        try:
            if folder not in scopes:
                scopes[folder] = self.inspect_folder(folder, requested)
            flagged = row["path"] in scopes[folder]
            if flagged:
                row["reasons"].append("This basename is already excluded by flagged_obs.dat.")
            with directory(self.root, folder) as fd:
                try:
                    os.stat(row["path"], dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    row["reasons"].append("The destination name is already in use.")
                    return "Filename conflict"
            if flagged:
                return "Requires review"
        except (OSError, ValueError):
            row["reasons"].append("Check folder permissions, flag lists and the current index with the operator.")
            return "Requires review"
        return "Ready"

    def classify(self, entries, names):
        candidates = defaultdict(list)
        counts, scopes = Counter(), {}
        requested = {row["path"] for row in entries.values()}
        rows = []
        for identifier, original in entries.items():
            row = dict(original, id=identifier, reasons=original["reasons"].copy(), warnings=[])
            row["status"] = self.propose(row, scopes, requested)
            if "header" in row:
                header = row["header"]
                row["header"] = {k: v for k, v in header.items() if k in ("OBJECT", "MOLECULE", "DATE-OBS")}
                if "mjd_utc" in row:
                    row["rest_frequency_hz"] = header["FREQ"]
            rows.append(row)
            if row["status"] == "New source" and ("file", row["sha256"]) not in self.matches:
                candidates[row["dataset"]].append(row)

        groups = new_groups(self, candidates, names)
        for key, members in candidates.items():
            group = groups[key]
            for row in members:
                row["group"] = key
                row["band"] = band_label(group["band"])
                if group["name"]:
                    row["destination"] = str(Path(group["name"]) / group["band"] / row["path"])
                if group["blocked"]:
                    row["reasons"].append(group["blocked"])
                elif group["existing"]:
                    row["status"] = "New band"
        by_time = defaultdict(list)
        for row in rows:
            counts.update((kind, value) for kind, value in evidence(row) if value is not None)
            by_time[identity(row)].append(row)

        def match(key):
            if key in self.matches:
                return self.matches[key]
            if counts[key] > 1:
                return "another file in this batch"

        for row in rows:
            duplicate, collision, same_time, samples = map(match, evidence(row))
            if duplicate:
                row["status"] = "Duplicate"
                row["reasons"].append("Identical original SHA-256 matches " + duplicate + ".")
            elif row["status"] != "Invalid":
                if collision:
                    row["status"] = "Filename conflict"
                    row["reasons"].append("Destination name conflicts with " + collision + ".")
                if (same_time and row.get("group") and ("time", identity(row)) not in self.matches
                        and row.get("destination") and not collision
                        and all((item.get("dataset"), item.get("destination"), item.get("sha256"))
                                in self.history.ties for item in by_time[identity(row)])):
                    # Only a trusted previous generation can prove both exact occurrences coexisted.
                    row["warnings"].append("Shared UTC MJD. Exact originals coexisted in the historical index.")
                    groups[row["group"]]["restored"].append(row["path"])
                elif same_time:
                    if row["status"] != "Filename conflict":
                        row["status"] = "Possible re-reduction"
                    row["reasons"].append("Same OBJECT, transition and UTC MJD as " + same_time + ".")
                if samples:
                    row["warnings"].append("Both native polarization arrays, grid and units match " + samples +
                                          ". This alone does not identify an observation.")
                elif self.legacy:
                    row["warnings"].append("Some older index records lack spectral comparisons.")
            row["blockers"] = row["reasons"].copy()
            row["reasons"].extend(row["warnings"])
            if row["status"] == "Ready" and row["dataset"] in self.folders:
                row["reasons"].append("Exact OBJECT and transition match an eligible live dataset.")
            if row["status"] in ("New source", "New band"):
                groups[row["group"]]["count"] += 1
        return rows, {k: group for k, group in groups.items() if group["count"]}


class Catalogue:
    def __init__(self, archive, resources):
        self.archive = archive
        self.resources = resources
        self.lock = Lock()
        self.current = None

    def inventory(self):
        with self.lock:
            (choices, _), version = self.archive.snapshot(versioned=True)
            if self.current is None or self.current.version != version:
                fd = os.open(self.archive.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream, ZipFile(stream) as zipped:
                    if fingerprint(os.fstat(fd)) != version:
                        stale()
                    estimate = zipped.getinfo("cache.json").file_size * 8
                    with self.resources.begin("load", memory=estimate):
                        self.current = Inventory(self.archive, choices, version, zipped)
            return self.current

    def review(self, entries, names):
        inventory = self.inventory()
        return inventory, *inventory.classify(entries, names)
