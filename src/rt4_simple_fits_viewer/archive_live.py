"""Operator-built generations of the live reduced FITS catalogue."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from hashlib import sha256
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from threading import Lock
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from zlib import error as ZlibError

from .archive import (ArchiveConfigError, BAND_NAMES, FLAG_FILENAME, SOURCE,
                      approved_dataset, has_text, validate_entry)
from .archive_pilot import (associate_flags, dataset_id, group_observations,
                            read_observation, read_sidecar, walk)


SCHEMA = "rt4-live-index-v1"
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


def fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def layout(path):
    if path.name == FLAG_FILENAME:
        return False
    if len(path.parts) == 1:
        return SOURCE.fullmatch(path.name)
    if len(path.parts) == 2:
        return path.name in BAND_NAMES
    return True


def band_folder(path):
    return Path(*path.parts[:2])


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


def scan(directory, stage, previous):
    cache = {}
    locations = defaultdict(set)
    labels = defaultdict(Counter)
    skipped, issues = [], []
    sidecars, unsafe = {}, set()
    reused = 0

    for path, kind, value in walk(directory, descend=layout, strict=True):
        name = path.as_posix()
        if kind == "error":
            skipped.append({"path": name, "reason": value})
            if path.name == FLAG_FILENAME:
                unsafe.add(path.parent)
            continue
        if kind == "directory" or (kind == "auxiliary" and path.name != FLAG_FILENAME):
            continue
        if len(path.parts) < 3 or "\\" in name or os.fsencode(name).decode(errors="replace") != name:
            skipped.append({"path": name, "reason": "Unsupported path or outside a source band"})
            continue
        if kind == "auxiliary":
            try:
                sidecars[path.parent] = read_sidecar(value, path)
            except (PermissionError, ValueError) as exc:
                unsafe.add(path.parent)
                issues.append({"path": name, "reason": str(exc)})
            continue

        before = fingerprint(os.stat(path.name, dir_fd=value, follow_symlinks=False))
        old = previous.get(name)
        if old and old["stat"] == before and "sha256" in old["row"]:
            row = old["row"]
            reused += 1
        else:
            row = read_observation(value, path, stage, band=path.parts[1], strict=True)
            if path.parts[1] == "k_band":
                row["reasons"].append("No verified K-band transition in the pilot")
            if before != fingerprint(os.stat(path.name, dir_fd=value, follow_symlinks=False)):
                raise ArchiveConfigError(f"File changed during refresh: {name}")
        cache[name] = {"stat": before, "row": row}
        label = row.get("header", {}).get("OBJECT")
        if has_text(label):
            locations[label].add(path.parts[0])
            labels[path.parent.as_posix()][label] += 1
            if path.parent != band_folder(path):
                labels[band_folder(path).as_posix()][label] += 1

    entries, rejected = group_observations((item["row"] for item in cache.values()), locations)
    candidates = live_flags(entries, sidecars, labels, unsafe, issues)
    review = {
        "files": rejected, "skipped": skipped, "flag_files": issues,
        "multiple_labels": {k: v for k, v in labels.items() if len(v) > 1},
        "multiple_locations": {k: sorted(v) for k, v in locations.items() if len(v) > 1},
    }
    stats = {
        "fits_files": len(cache), "reused": reused, "scanned": len(cache) - reused,
        "datasets": len(candidates), "candidate_files": sum(d["observation_count"] for d in candidates),
        "withheld_datasets": len(entries) - len(candidates),
        "review_files": len(rejected), "skipped_entries": len(skipped), "flag_review_items": len(issues),
    }
    return cache, candidates, review, stats


def metadata(zipped, root):
    info = json.loads(zipped.read("index.json"))
    if info["schema"] != SCHEMA or info["root"] != str(root):
        raise ArchiveConfigError("Live index schema or archive root mismatch.")
    return info


def inventory_digest(items):
    return sha256(json.dumps(sorted(items), separators=(",", ":")).encode()).hexdigest()


def publish(target, root, cache, entries, review, stats):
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
                write(f"datasets/{key}.json", entry)
            write("cache.json", cache)
            write("review.json", review)
            write("index.json", {"schema": SCHEMA, "root": str(root), "stats": stats,
                                 "inventory": {k: inventory_digest(v) for k, v in by_band.items()},
                                 "generated_utc": datetime.now(timezone.utc).isoformat(), "datasets": listing})
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def publication_lock(root, index, *, wait=False):
    import fcntl
    from .archive_write import recover

    parent = os.open(index.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(parent, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        recover(root, index, parent)
        yield parent
    finally:
        os.close(parent)


def refresh(root, index):
    """Serialize publishers, then atomically replace a complete generation."""
    root, index = paths(root, index)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with publication_lock(root, index) as parent:
        previous = {}
        if index.exists():
            with ZipFile(index) as zipped:
                metadata(zipped, root)
                previous = json.loads(zipped.read("cache.json"))
        with TemporaryDirectory(dir=index.parent) as scratch:
            directory = os.open(root, flags)
            try:
                cache, entries, review, stats = scan(directory, Path(scratch) / "observation.fits", previous)
                if not os.path.samestat(os.fstat(directory), root.stat(follow_symlinks=False)):
                    raise ArchiveConfigError("Archive root changed during refresh.")
            finally:
                os.close(directory)
            target = Path(scratch) / "generation.zip"
            publish(target, root, cache, entries, review, stats)
            os.replace(target, index)
            os.fsync(parent)
            return stats


class LiveArchive:
    """Cache enabled choices, swapping the whole mapping on publication."""

    def __init__(self, root, index, enabled, *, enable_all=False):
        if enable_all:
            if enabled is not None:
                raise ArchiveConfigError("ARCHIVE_ENABLE_ALL and ARCHIVE_ENABLED are mutually exclusive.")
            self.enabled = None
        else:
            if (not isinstance(enabled, (list, tuple)) or not enabled
                    or not all(isinstance(key, str) and DATASET_ID.fullmatch(key) for key in enabled)
                    or len(set(enabled)) != len(enabled)):
                raise ArchiveConfigError("Enable one or more distinct rt4-v1 dataset IDs.")
            self.enabled = tuple(enabled)
        self.lock = Lock()
        self.version = None
        try:
            self.root, self.index = paths(root, index)
            self.snapshot()
        except (OSError, TypeError, ValueError) as exc:
            raise ArchiveConfigError(f"Cannot load live archive index: {exc}") from exc

    def snapshot(self):
        with self.lock:
            try:
                from .archive_write import journal_path
                if journal_path(self.index).exists():
                    with publication_lock(self.root, self.index, wait=True):
                        pass
                info = self.index.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise ArchiveConfigError("Expected a regular index file.")
                if fingerprint(info) != self.version:
                    self.current, self.version = self._read_generation()
                return self.current
            except (BadZipFile, ZlibError, KeyError, TypeError, OSError, ValueError) as exc:
                raise ArchiveConfigError("Cannot read live index.") from exc

    def _read_generation(self):
        # The descriptor pins the generation even if the next refresh
        # replaces its pathname while we are reading these entries.
        fd = os.open(self.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream, ZipFile(stream) as zipped:
            generation = metadata(zipped, self.root)
            # Only the published dataset mapping defines eligible IDs. Resolve
            # it anew on each generation, retaining explicit selection order.
            listing = generation["datasets"]
            keys = self.enabled
            if keys is None:
                keys = sorted(listing, key=lambda k: (listing[k]["object"], listing[k]["transition"], k))
            choices = {}
            for key in keys:
                if key not in listing:
                    continue
                if (self.version and generation.get("flag_parent") == self.version
                        and listing[key]["band"] != generation["changed_band"]):
                    choices[key] = self.current[0][key]
                    continue
                entry = json.loads(zipped.read(f"datasets/{key}.json"))
                validate_entry(entry, live=True)
                if entry["dataset_id"] != key or dataset_id(entry["object"], entry["transition"]) != key:
                    raise ArchiveConfigError("Live dataset ID mismatch.")
                choices[key] = approved_dataset(self.root, entry, {})
            return (choices, generation["generated_utc"]), fingerprint(os.fstat(fd))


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
