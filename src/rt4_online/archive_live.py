"""Operator-built generations of the live reduced FITS catalogue."""

import argparse
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from zlib import error as ZlibError

from ncu_salsa_rt4.spectral_axis import FULL_BAND

from .archive import (ArchiveConfigError, FILENAME_MISMATCH, FLAG_FILENAME, SOURCE,
                      approved_dataset, band_folder, has_text, validate_entry)
from .archive_index import FileEvidence, Generation, MappingSnapshot, WriteEvidence
from .archive_pilot import (associate_flags, cached_source_frames, dataset_id, fingerprint, group_observations,
                            read_observation, read_sidecar, walk)
from .transitions import IDENTIFICATION_POLICY, load_registry, published_registry, valid_sub_cat


LEGACY_SCHEMA = "rt4-live-index-v1"
SCHEMA = "rt4-live-index-v2"
DATASET_ID = re.compile(r"rt4-v1-[0-9a-f]{64}")


def paths(root, index):
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ArchiveConfigError("Live archives require no-follow, directory-relative opens.")
    root, index = Path(root), Path(index)
    if root.resolve(strict=True) != root.absolute() or not root.is_dir():
        raise ArchiveConfigError("Live root must be a directory without symlink components.")
    root = root.absolute()
    index = index.parent.resolve(strict=True) / index.name
    if index.is_relative_to(root) or index.is_symlink() or (index.exists() and not index.is_file()):
        raise ArchiveConfigError("Use a regular index file outside the archive root.")
    return root, index


def layout(path):
    if path.name == FLAG_FILENAME:
        return False
    if len(path.parts) == 1:
        return SOURCE.fullmatch(path.name)
    if len(path.parts) == 2:
        return valid_sub_cat(path.name)
    return True


def live_flags(entries, sidecars, labels, unsafe, issues):
    """Keep local lists local, and retain a band list across nested additions."""
    def scope(folder):
        band = band_folder(folder)
        return band if band in sidecars else folder

    candidates = []
    for entry in entries:
        folders = {Path(row["path"]).parent for row in entry["observations"]}
        band = band_folder(next(iter(folders)))
        relevant = folders | {band}
        lists = relevant.intersection(sidecars)
        ambiguous = len(lists) > 1 or (len(folders) > 1 and lists and band not in lists)
        if unsafe & relevant or ambiguous:
            issues.append({"dataset_id": entry["dataset_id"], "reason": "Unsafe or ambiguous flag file",
                           "paths": [str(p / FLAG_FILENAME) for p in sorted(lists | (unsafe & relevant))]})
            continue
        candidates.append(entry)
    invalid = associate_flags(candidates, sidecars, labels, issues, scope=scope)
    # A shared list is also the optimistic baseline for a dataset with zero matches.
    for entry in candidates:
        folders = {scope(Path(row["path"]).parent) for row in entry["observations"]}
        if len(folders) == 1 and (parent := folders.pop()) in sidecars:
            entry["flag_file"] = sidecars[parent][0]
    return [entry for entry in candidates if entry["dataset_id"] not in invalid]


def supported_path(path, name):
    return len(path.parts) >= 3 and "\\" not in name and os.fsencode(name).decode(errors="replace") == name


def cached_row(old, before, migrating):
    if not old or "audit" not in old or old["stat"] != before:
        return None
    row = old["row"]
    if "mjd_utc" not in row or "sha256" not in row:
        return None
    if migrating and row["reasons"]:
        # v1 mixed policy and scientific errors. Only split known reasons.
        # Re-read other rejected files once rather than erase an independent failure.
        policy = {"Unrecognized MOLECULE transition", "FREQ outside verified settings for MOLECULE",
                  "Legacy-only FREQ with polarization rest cards", "Band directory disagrees with MOLECULE"}
        independent = [reason for reason in row["reasons"] if reason not in policy]
        if any(reason != FILENAME_MISMATCH for reason in independent):
            return None
        return dict(row, reasons=independent)
    return row


def live_validation(row):
    """Only live discovery treats the shared reader's filename check as provenance."""
    if FILENAME_MISMATCH not in row["reasons"]:
        return row
    # Copy the old cache row so refresh detects and publishes the migration.
    reasons = [reason for reason in row["reasons"] if reason != FILENAME_MISMATCH]
    # Check contradictory declarations within this file, never across epochs.
    # Both original HDUs' position cards are available in the existing cache.
    primary, header = row.get("primary", {}), row["header"]
    for key in ("SRC_RA", "SRC_DEC", "EQUINOX"):
        if key in primary and key in header and primary[key] != header[key]:
            reasons.append(f"HDU 0 {key} disagrees with HDU 1")
    frames = {hdu[key] for hdu in (primary, header) for key in ("RADESYS", "RADECSYS") if key in hdu}
    if len(frames) > 1:
        reasons.append("Contradictory celestial reference frames.")
    return dict(row, reasons=reasons, warnings=[*row.get("warnings", ()), FILENAME_MISMATCH])


def discovery(directory, observe=None):
    """Use one ordered walk and the same fingerprints for scanning and verification."""
    for path, kind, value in walk(directory, descend=layout, strict=True, stamped=True):
        if kind == "directory" or (kind == "auxiliary" and path.name != FLAG_FILENAME):
            continue
        name = path.as_posix()
        if kind == "error":
            stamp = value
        else:
            value, info = value
            supported = supported_path(path, name)
            stamp = fingerprint(info) if supported or observe is not None else None
            if not supported:
                kind, value = "unsupported", "Unsupported path or outside a source band"
        if observe is not None:
            observe(name, kind, stamp)
        yield path, kind, value, stamp


def scan(directory, stage, previous, registry, migrating, audit=None, *, sidecars_out=None,
         observe=None, reuse=None, timings=None, delta=None):
    cache = {}
    locations = defaultdict(set)
    labels = defaultdict(Counter)
    skipped, issues = [], []
    sidecars, unsafe = {}, set()
    flag_stats = {}
    reused = frame_checks = 0
    decode_seconds = 0.0

    for path, kind, value, before in discovery(directory, observe):
        name = path.as_posix()
        if kind in ("error", "unsupported"):
            skipped.append({"path": name, "reason": value})
            if kind == "error" and path.name == FLAG_FILENAME:
                unsafe.add(path.parent)
            continue
        options = {"expected": before} if observe is not None else {}
        if kind == "auxiliary":
            flag_stats[name] = before
            try:
                sidecars[path.parent] = read_sidecar(value, path, **options)
            except (PermissionError, ValueError) as exc:
                unsafe.add(path.parent)
                issues.append({"path": name, "reason": str(exc)})
            continue

        if delta is not None and not delta.includes(name):
            continue
        row = (reuse(previous.get(name), before) if reuse is not None
               else cached_row(previous.get(name), before, migrating))
        if row is not None:
            reused += 1
            evidence = previous[name]["audit"]
            if FILENAME_MISMATCH in row["reasons"]:
                row = cached_source_frames(value, path, stage, row)
                frame_checks += 1
        else:
            if timings is not None:
                started = monotonic()
            row = read_observation(value, path, stage, strict=True, **options)
            if timings is not None:
                decode_seconds += monotonic() - started
            evidence = row.pop("_audit", None)
            if before != fingerprint(os.stat(path.name, dir_fd=value, follow_symlinks=False)):
                raise ArchiveConfigError(f"File changed during refresh: {name}")
        row = live_validation(row)
        cache[name] = {"stat": before, "row": row, "audit": evidence}

    if delta is not None:
        reused += delta.expand(cache, skipped, issues, sidecars, unsafe, flag_stats)
    for name, item in cache.items():
        path = Path(name)
        row = item["row"]
        label = row.get("header", {}).get("OBJECT")
        if has_text(label):
            locations[label].add(path.parts[0])
            labels[path.parent.as_posix()][label] += 1
            if path.parent != band_folder(path):
                labels[band_folder(path).as_posix()][label] += 1

    def classified():
        # Recompute registry and location checks even for previously withheld rows.
        for name, item in cache.items():
            if timings is not None:
                before = monotonic()
            decision = registry.classify(item["row"], name.split("/", 2)[1])
            if timings is not None:
                timings["registry"] += monotonic() - before
            yield decision

    if timings is not None:
        started = monotonic()
        timings["registry"] = 0.0
    entries, rejected = group_observations(classified(), locations)
    # Capture discovery inputs before association adds derived review issues.
    auxiliary = {"flags": {record["path"]: record["sha256"] for record, _ in sidecars.values()},
                 "issues": sha256(json.dumps([skipped, issues], sort_keys=True).encode()).hexdigest()}
    candidates = live_flags(entries, sidecars, labels, unsafe, issues)
    if timings is not None:
        timings.update(decode=decode_seconds, classification=monotonic() - started)
    if sidecars_out is not None:
        sidecars_out.update(sidecars)
    review = {
        "files": rejected, "skipped": skipped, "flag_files": issues,
        "multiple_labels": {k: v for k, v in labels.items() if len(v) > 1},
        "multiple_locations": {k: sorted(v) for k, v in locations.items() if len(v) > 1},
    }
    stats = {
        "fits_files": len(cache), "reused": reused, "scanned": len(cache) - reused,
        "cached_frame_checks": frame_checks,
        "datasets": len(candidates), "candidate_files": sum(d["observation_count"] for d in candidates),
        "withheld_datasets": len(entries) - len(candidates),
        "review_files": len(rejected), "skipped_entries": len(skipped), "flag_review_items": len(issues),
    }
    if audit is not None:
        from io import BytesIO
        from .flags import exclusions
        from .datasets import ViewerError
        flags = {}
        for folder, (_, raw) in sidecars.items():
            try:
                flags[folder] = exclusions(BytesIO(raw))
            except ViewerError:
                flags[folder] = None
        audit.update(cache=cache, entries=candidates, flags=flags, skipped=skipped, registry=registry,
                     flag_stats=flag_stats, root_identity=fingerprint(os.fstat(directory))[:2])
    return cache, candidates, review, stats, auxiliary, flag_stats


def metadata(zipped, root, *, upgrading=False):
    info = json.loads(zipped.read("index.json"))
    if not upgrading and (info["schema"] == LEGACY_SCHEMA or info.get("spectral_policy") != FULL_BAND):
        raise ArchiveConfigError("Run rt4-archive-refresh to migrate the live index.")
    if info["schema"] not in (SCHEMA, LEGACY_SCHEMA) or info["root"] != str(root):
        raise ArchiveConfigError("Live index schema or archive root mismatch.")
    return info


def inventory_digest(items):
    return sha256(json.dumps(sorted(items), separators=(",", ":")).encode()).hexdigest()


def publish(target, root, cache, entries, review, stats, auxiliary, registry):
    def write(name, data):
        zipped.writestr(name, json.dumps(data, allow_nan=False, separators=(",", ":")))

    with target.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=1) as zipped:
            by_band = defaultdict(list)
            for path, item in cache.items():
                by_band[str(band_folder(Path(path)))].append((path, item["stat"]))
            listing = {}
            for entry in entries:
                validate_entry(entry, live=True)
                key = entry["dataset_id"]
                listing[key] = {k: entry[k] for k in ("object", "transition", "observation_count")}
                listing[key]["band"] = str(band_folder(Path(entry["observations"][0]["path"])))
                # Derived live summary only. Keep the original entry and pinned digest format unchanged.
                listing[key]["excluded_count"] = entry.pop("excluded_count", 0)
                write(f"datasets/{key}.json", entry)
            write("cache.json", cache)
            write("review.json", review)
            write("index.json", {"schema": SCHEMA, "spectral_policy": FULL_BAND, "root": str(root), "stats": stats, "auxiliary": auxiliary,
                                 "identification_policy": IDENTIFICATION_POLICY,
                                 "transition_digest": registry.digest, "transitions": registry.document(),
                                 "inventory": {k: inventory_digest(v) for k, v in by_band.items()},
                                 "generated_utc": datetime.now(timezone.utc).isoformat(), "datasets": listing})
        stream.flush()
        os.fsync(stream.fileno())


def require_no_pending(index):
    for suffix in (".flags-pending", ".import-pending"):
        if os.path.lexists(index.with_name(index.name + suffix)):
            raise ArchiveConfigError("Pending archive transaction. Recover under the write lock before auditing.")


@contextmanager
def publication_lock(root, index, *, wait=False, readonly=False):
    import fcntl
    from .archive_write import recover
    from .archive_import import recover_import

    parent = os.open(index.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(parent, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        if readonly:
            require_no_pending(index)
        else:
            recover(root, index, parent)
            recover_import(root, index, parent)
        yield parent
    finally:
        os.close(parent)


@contextmanager
def refresh_lock(index):
    """Serialize scans separately from the short publication critical section."""
    import fcntl

    path = index.with_name(index.name + ".refresh.lock")
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ArchiveConfigError("Invalid refresh lock.")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def refresh(root, index):
    root, index = paths(root, index)
    with refresh_lock(index):
        return refresh_locked(root, index)


def changes(current, previous):
    return {"added": len(current.keys() - previous.keys()), "removed": len(previous.keys() - current.keys()),
            "modified": sum(current[k] != previous[k] for k in current.keys() & previous.keys())}


def verify_inputs(directory, cache, flag_stats):
    """Catch removals, transfers and late additions while staging a changed ZIP."""
    seen = 0
    for path, kind, _, stamp in discovery(directory):
        if kind in ("error", "unsupported"):
            continue
        name = path.as_posix()
        expected = flag_stats.get(name) if kind == "auxiliary" else cache.get(name, {}).get("stat")
        if expected != stamp:
            raise ArchiveConfigError(f"File changed during refresh: {name}")
        seen += 1
    if seen != len(cache) + len(flag_stats):
        raise ArchiveConfigError("Archive membership changed during refresh.")


def refresh_locked(root, index, audit=None, *, parent_fd=None, registry=None, replacement=None, import_cache=None,
                   require_unchanged=False):
    """Run under the scan lease or an exclusive import publication/recovery lock."""
    def guard():
        if parent_fd is not None:
            return nullcontext(parent_fd)
        return publication_lock(root, index, readonly=True) if audit is not None else publication_lock(root, index)

    root, index = paths(root, index)
    pinned = registry is not None
    registry = registry or load_registry()
    previous, info, version = {}, {}, None
    with guard():
        stream = index.open("rb") if index.exists() else None
    if stream:
        with stream, ZipFile(stream) as zipped:
            version = fingerprint(os.fstat(stream.fileno()))
            info = metadata(zipped, root, upgrading=not pinned and replacement is None)
            raw = zipped.read("cache.json")
            if import_cache is None:
                previous = json.loads(raw)
            else:
                # Import alone holds the publication lock through both scans.
                # Still inflate and check CRC and exact cache content on each read.
                identity = (tuple(version), sha256(raw).digest())
                if import_cache and identity not in import_cache:
                    raise ArchiveConfigError("Index changed during import.")
                if not import_cache:
                    import_cache[identity] = json.loads(raw)
                previous = import_cache[identity]
            del raw
            if (pinned or replacement is not None) and published_registry(info) != registry:
                raise ArchiveConfigError("Transition policy changed during publication.")

    with TemporaryDirectory(dir=index.parent, prefix=".refresh-") as scratch:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            cache, entries, review, stats, auxiliary, flag_stats = scan(
                directory, Path(scratch) / "observation.fits",
                previous if info.get("spectral_policy") == FULL_BAND else {}, registry, "transition_digest" not in info, audit)
            if previous and not cache:
                raise ArchiveConfigError("Previously populated archive is empty. Check the mount and archive root.")
            if info.get("datasets") and not entries and not any("mjd_utc" in item["row"] for item in cache.values()):
                raise ArchiveConfigError("No readable FITS remain. Check permissions, transfers and the mount.")
            stats.update(changes({k: v["stat"] for k, v in cache.items()},
                                 {k: v["stat"] for k, v in previous.items()}))
            stats["flag_changes"] = changes(auxiliary["flags"], info.get("auxiliary", {}).get("flags", {}))
            if replacement is not None:
                from .archive_replacement import validate_generation
                if registry.digest != replacement["transition_digest"]:
                    raise ArchiveConfigError("Transition registry changed during replacement.")
                validate_generation(entries, stats, auxiliary, info, replacement)
            changed = (info.get("schema") != SCHEMA or info.get("spectral_policy") != FULL_BAND
                       or info.get("identification_policy") != IDENTIFICATION_POLICY
                       or cache != previous or auxiliary != info.get("auxiliary")
                       or any("excluded_count" not in item for item in info.get("datasets", {}).values())
                       or registry.digest != info.get("transition_digest")
                       or registry.document() != info.get("transitions"))
            if changed and require_unchanged:
                raise ArchiveConfigError("Archive changed since preview. Refresh and review again.")
            target = Path(scratch) / "generation.zip"
            if changed:
                started = monotonic()
                publish(target, root, cache, entries, review, stats, auxiliary, registry)
                staged = monotonic() - started
                verify_inputs(directory, cache, flag_stats)

            with guard() as parent:
                if not pinned and load_registry().digest != registry.digest:
                    raise ArchiveConfigError("Transition registry changed during refresh. Retry refresh.")
                if not os.path.samestat(os.fstat(directory), root.stat(follow_symlinks=False)):
                    raise ArchiveConfigError("Archive root changed during refresh.")
                current = fingerprint(index.stat(follow_symlinks=False)) if index.exists() else None
                if current != version:
                    raise ArchiveConfigError("Index changed during refresh. Retry against the newer generation.")
                if changed:
                    started = monotonic()
                    os.replace(target, index)
                    os.fsync(parent)
                    stats["publication_seconds"] = staged + monotonic() - started
                else:
                    stats["publication_seconds"] = 0
                if audit is not None:
                    audit["generation"] = fingerprint(index.stat(follow_symlinks=False))
                stats["published"] = changed
                return stats
        finally:
            os.close(directory)


class ZipEvidence:
    """Classify every cached file with the registry from this same descriptor."""

    def __init__(self, zipped, root):
        self._zipped = zipped
        info = metadata(zipped, root)
        self.registry = published_registry(info)
        self.flag_digests = info.get("auxiliary", {}).get("flags", {})

    def files(self) -> Iterator[FileEvidence]:
        for name, item in json.loads(self._zipped.read("cache.json")).items():
            row = self.registry.classify(item["row"], name.split("/", 2)[1])
            yield FileEvidence(name, item.get("stat"), row)


def enabled_ids(enabled, enable_all):
    if enable_all:
        if enabled is not None:
            raise ArchiveConfigError("ARCHIVE_ENABLE_ALL and ARCHIVE_ENABLED are mutually exclusive.")
        return None
    else:
        if (not isinstance(enabled, (list, tuple)) or not enabled
                or not all(isinstance(key, str) and DATASET_ID.fullmatch(key) for key in enabled)
                or len(set(enabled)) != len(enabled)):
            raise ArchiveConfigError("Enable one or more distinct rt4-v1 dataset IDs.")
        return tuple(enabled)


class LiveArchive:
    """Cache enabled choices, swapping the whole mapping on publication."""

    def __init__(self, root, index, enabled, *, enable_all=False):
        self.enabled = enabled_ids(enabled, enable_all)
        self.lock = Lock()
        self.version = None
        self._validated = {}
        try:
            self.root, self.index = paths(root, index)
            registry = load_registry()
            self.snapshot()
            if self.registry.digest != registry.digest:
                raise ArchiveConfigError("Transition registry changed. Run rt4-archive-refresh before startup.")
        except (OSError, TypeError, ValueError) as exc:
            raise ArchiveConfigError(f"Cannot load live archive index: {exc}") from exc

    def read(self) -> MappingSnapshot:
        (choices, generated), version = self.snapshot(versioned=True)
        return MappingSnapshot(choices, Generation(generated, sha256(str(version).encode()).hexdigest()))

    @contextmanager
    def evidence(self, version, resources) -> Iterator[WriteEvidence | None]:
        """Pin the reviewed physical generation or signal that review must restart."""
        fd = os.open(self.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream, ZipFile(stream) as zipped:
            if fingerprint(os.fstat(fd)) != version:
                yield None
                return
            estimate = zipped.getinfo("cache.json").file_size * 8
            with resources.begin("load", memory=estimate):
                yield ZipEvidence(zipped, self.root)

    def snapshot(self, *, versioned=False):
        with self.lock:
            try:
                from .archive_write import journal_path
                from .archive_import import pending_path
                if journal_path(self.index).exists() or pending_path(self.index).exists():
                    with publication_lock(self.root, self.index, wait=True):
                        pass
                info = self.index.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise ArchiveConfigError("Expected a regular index file.")
                if fingerprint(info) != self.version:
                    self.current, self.version, self.registry = self._read_generation()
                return (self.current, self.version) if versioned else self.current
            except ArchiveConfigError:
                raise
            except (BadZipFile, ZlibError, KeyError, TypeError, OSError, ValueError, IndexError, AttributeError) as exc:
                raise ArchiveConfigError("Cannot read live index.") from exc

    def _read_generation(self):
        # The descriptor pins the generation even if the next refresh
        # replaces its pathname while we are reading these entries.
        fd = os.open(self.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream, ZipFile(stream) as zipped:
            generation = metadata(zipped, self.root)
            if "transition_digest" not in generation:
                raise ArchiveConfigError("Run rt4-archive-refresh to migrate the live index.")
            registry = published_registry(generation)
            # Only the published dataset mapping defines eligible IDs. Resolve
            # it anew on each generation, retaining explicit selection order.
            listing = generation["datasets"]
            keys = self.enabled
            if keys is None:
                keys = sorted(listing, key=lambda k: (listing[k]["object"], listing[k]["transition"], k))
            choices = {}
            validated = {}
            for key in keys:
                if key not in listing:
                    continue
                summary = listing[key]
                rule = registry.lines.get(summary["transition"])
                if not rule or Path(summary["band"]).name != rule.sub_cat:
                    raise ArchiveConfigError("Live dataset disagrees with the published transition registry.")
                # Read every enabled ZIP member (including its CRC) before
                # reusing immutable objects from the last successful generation.
                raw = zipped.read(f"datasets/{key}.json")
                evidence = (registry.digest, json.dumps(summary, sort_keys=True), sha256(raw).digest())
                prior = self._validated.get(key)
                if prior and prior[0] == evidence:
                    choices[key] = prior[1]
                    validated[key] = prior
                    continue
                entry = json.loads(raw)
                validate_entry(entry, live=True)
                if (entry["dataset_id"] != key or dataset_id(entry["object"], entry["transition"]) != key
                        or entry["object"] != summary["object"] or entry["transition"] != summary["transition"]):
                    raise ArchiveConfigError("Live dataset ID mismatch.")
                choices[key] = approved_dataset(self.root, entry, {}, excluded_count=summary.get("excluded_count"),
                                                registry=registry)
                validated[key] = (evidence, choices[key])
            self._validated = validated
            return (choices, generation["generated_utc"]), fingerprint(os.fstat(fd)), registry


def main(argv=None):
    parser = argparse.ArgumentParser(description="Refresh index for the live RT4 archive.", allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True, help="Read-only reduced FITS tree")
    parser.add_argument("--index", type=Path, required=True, help="Generated ZIP file outside the FITS tree")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(refresh(args.root, args.index), sort_keys=True))
    except (OSError, ValueError, BadZipFile, KeyError, ZlibError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
