"""Read-only inventory of reduced RT4 files. No catalog or workspace mutation."""

import argparse
import bz2
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import re
from shutil import copyfileobj
import stat
from tempfile import TemporaryDirectory
from zlib import error as ZlibError

import numpy as np
from fitsio import FITS
from ncu_salsa_rt4 import FitsLoadError, FitsSpectrum

from .archive import FILENAME_MISMATCH, FLAG_FILENAME
from .datasets import ViewerError
from .transitions import IDENTIFICATION_POLICY, REST_KEYS, load_registry, rest_conflicts
from .flags import FITS_NAME, MAX_FLAG_BYTES, exclusions


NAME = re.compile(r"([^_]+)_(?:[0-9]{6,8}(?:_AVR)?|[0-9]{5}noedt)\.fits", re.IGNORECASE)
CARDS = (*REST_KEYS, "OBJECT", "MOLECULE", "DATE-OBS", "TIME", "TIMESYS", "MJD-OBS",
         "SRC_RA", "SRC_DEC", "EQUINOX", "AZ", "Z", "FRQ_MID", "FRQ_RANG")
PROVENANCE = {
    "source_label": "HDU 1 OBJECT (physical source unverified)",
    "transition": "HDU 1 RT4 FREQ in Hz checked against all supplied rest cards. MOLECULE is provenance.",
    "identification_policy": IDENTIFICATION_POLICY,
    "mjd_utc": "SALSA FitsSpectrum from HDU 1 DATE-OBS, UTC, days",
    "hints": "Directory names and filename prefix only",
}


class InputChanged(OSError):
    """A strict walk or a pinned descriptor detected concurrent modification."""


def walk(directory, relative=Path(), *, descend=None, strict=False, stamped=False):
    """Open children relative to a pinned directory, never dereference a link."""
    try:
        if strict:
            started = os.fstat(directory).st_mtime_ns
        names = sorted(os.listdir(directory))
    except OSError as exc:
        if strict:
            raise
        yield relative, "error", exc.strerror
        return
    for name in names:
        path = relative / name
        try:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                if descend and not descend(path):
                    yield path, "error", "Directory outside the archive layout"
                    continue
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                try:
                    yield path, "directory", None
                    yield from walk(child, path, descend=descend, strict=strict, stamped=stamped)
                finally:
                    os.close(child)
            elif stat.S_ISLNK(mode):
                yield path, "error", "Symlink skipped"
            elif not stat.S_ISREG(mode):
                yield path, "error", "Non-regular entry skipped"
            elif FITS_NAME.search(name):
                yield path, "fits", (directory, info) if stamped else directory
            else:
                yield path, "auxiliary", (directory, info) if stamped else directory
        except OSError as exc:
            if strict:
                raise
            yield path, "error", exc.strerror
    if strict and os.fstat(directory).st_mtime_ns != started:
        raise InputChanged(f"Directory changed during refresh: {relative}")


class UploadFormatError(ValueError):
    """A safe, actionable explanation for the review table."""


def fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def check_input(info, expected):
    if expected is not None and fingerprint(info) != expected:
        raise InputChanged


def stage_file(directory, name, stage, row, limit=None, *, expected=None):
    """Hash original bytes and give CFITSIO only a private, literal path."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        before = os.fstat(fd)
        check_input(before, expected)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("File type changed during scan")
        digest = sha256()
        with stage.open("wb") as target:
            while block := source.read(256 * 1024):
                digest.update(block)
                target.write(block)
        after = os.fstat(fd)
        check_input(after, expected)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("File changed during scan")
    row.update(size_bytes=before.st_size, sha256=digest.hexdigest())
    with stage.open("rb") as raw:
        opener = {b"\x1f\x8b": gzip.open, b"BZ": bz2.open}.get(raw.read(2))
    if not opener:
        return stage
    expanded = stage.with_name("expanded.fits")
    with opener(stage, "rb") as source, expanded.open("wb") as target:
        if limit is None:
            copyfileobj(source, target)
        else:
            while block := source.read(256 * 1024):
                if target.tell() + len(block) > limit:
                    raise UploadFormatError("Expanded FITS exceeds 4 MiB. Choose a smaller observation.")
                target.write(block)
    return expanded


def numeric(value):
    return type(value) in (float, int) and isfinite(value)


AUDIT_KEYS = {*REST_KEYS, "MOLECULE", "ORIGIN", "SOFTWARE", "CREATOR", "VERSION", "RT4TUNE",
              "TRNVER", "TRNSHA", "FREQUNIT", "RESTUNIT", "FREQ1UNI", "FREQ2UNI"}


def read_cards(hdu, index, reasons, keys=CARDS, audit=None):
    # FITSHDR's dictionary interface silently collapses repeated keywords.
    values = {}
    for card in hdu.read_header_list():
        key = card["name"]
        if audit is not None and key in AUDIT_KEYS:
            value = card["value"]
            if isinstance(value, complex) or isinstance(value, float) and not isfinite(value):
                value = repr(value)
            audit.append([index, key, value, card.get("comment", "") if key in REST_KEYS else ""])
        if key not in keys:
            continue
        if key in values:
            reasons.append(f"Repeated HDU {index} {key} card")
        value = card["value"]
        if isinstance(value, complex) or isinstance(value, float) and not isfinite(value):
            reasons.append(f"Invalid HDU {index} {key} value")
            value = repr(value)
        values[key] = value
    return values


def with_source_frames(hdus, row):
    """Supplement a live filename discrepancy without changing the pinned card set."""
    # Keep frame errors in the same order whether header_issues already ran or not.
    result = dict(row, reasons=[])
    for i, field in enumerate(("primary", "header")):
        cards = read_cards(hdus[i], i, result["reasons"], ("RADESYS", "RADECSYS"))
        if cards:
            result[field] = {**row.get(field, {}), **cards}
    result["reasons"].extend(row["reasons"])
    return result


def cached_source_frames(directory, path, stage, row):
    """Earlier live indexes omitted both frame keywords. Reuse the validated spectrum."""
    observed = {}
    staged = stage_file(directory, path.name, stage, observed)
    if observed["sha256"] != row["sha256"]:
        raise ValueError(f"Cached FITS changed during frame verification: {path}")
    with FITS(str(staged)) as hdus:
        return with_source_frames(hdus, row)


def header_issues(cards, primary, metadata, prefix):
    source, hz = metadata.source_name, metadata.rest_frequency_hz
    if source.strip().upper() in {"UNKNOWN", "UNDEFINED", "N/A", "NONE", "?"}:
        yield "Unresolved OBJECT"
    if prefix and prefix != source:
        yield FILENAME_MISMATCH
    if ("FREQ1" in cards) != ("FREQ2" in cards):
        yield "Incomplete FREQ1/FREQ2 pair"
    for issue in metadata.polarization_grid_mismatches:
        yield f"Polarization grid conflict ({issue})"
    for hdu, header in enumerate((primary, cards)):
        yield from rest_conflicts(header, hdu, hz)
        for key in ("OBJECT", "DATE-OBS", "MOLECULE"):
            if key in header and header[key] != cards[key]:
                yield f"HDU {hdu} {key} disagrees with HDU 1"
        if "TIMESYS" in header and header["TIMESYS"] != "UTC":
            yield f"HDU {hdu} TIMESYS is not UTC"
        if "TIME" in header and header["TIME"] != metadata.iso_time:
            yield f"HDU {hdu} TIME disagrees with DATE-OBS"
        if "MJD-OBS" in header and (not numeric(header["MJD-OBS"]) or
                                   abs(header["MJD-OBS"] - metadata.mjd) > 1e-9):
            yield f"HDU {hdu} MJD-OBS disagrees with DATE-OBS"


def spectral_digest(hdu, record):
    """Compare stored hands including the edges SALSA zeros for analysis."""
    units = [(u.column_present, u.column_value, u.bunit_present, u.bunit_value)
             for u in (record.metadata.lhc_unit, record.metadata.rhc_unit)]
    digest = sha256(json.dumps([record.channel_count, units], default=str).encode())
    digest.update(np.asarray(record.velocity, dtype="<f8").tobytes())
    table = hdu.read(columns=["Pol 1", "Pol 2"])
    for column in ("Pol 1", "Pol 2"):
        samples = table[column][::-1]  # align FITS rows with SALSA velocity order
        mask = ~np.isfinite(samples)
        digest.update(mask.tobytes())
        digest.update(samples.dtype.str.encode())
        digest.update(samples[~mask].tobytes())
    return digest.hexdigest()


def inspect_upload(hdus, row):
    """Bound the table before SALSA materializes it. Retain review cards only in staging."""
    info = hdus[1].get_info()
    # CFITSIO TFLOAT and TDOUBLE. Variable-length columns have negative type codes.
    if (not 0 < info["nrows"] <= 65536 or info["ncols"] != 2
            or any(c["repeat"] != 1 or c["type"] not in (42, 82) for c in info["colinfo"])):
        raise UploadFormatError("Use a reduced binary table with two scalar floating-point polarization columns "
                                "and up to 65,536 channels.")
    row["channels"] = info["nrows"]
    row["products"] = info["colnames"]
    for i, field in enumerate(("primary", "header")):
        cards = row.setdefault(field, {})
        for card in hdus[i].read_header_list():
            key = card["name"]
            if key == "HISTORY":
                cards.setdefault("HISTORY", []).append(str(card["value"]))
                continue
            if key in CARDS or key in ("COMMENT", "", None):
                continue
            if key in cards:
                row["reasons"].append(f"Repeated HDU {i} {key} card")
            value = card["value"]
            cards[key] = value if isinstance(value, (str, bool)) or numeric(value) else repr(value)
        if len(json.dumps(cards)) > 8192:
            raise UploadFormatError("FITS metadata exceeds the import limit.")
        for key in ("FRQ_BEG", "FRQ_MID", "FRQ_END", "FRQ_RANG"):
            if key in cards and not numeric(cards[key]):
                row["reasons"].append(f"Invalid HDU {i} {key} value")
    for key in ("SRC_RA", "SRC_DEC", "EQUINOX", "RADESYS", "RADECSYS", "FRQ_RANG",
                "FRQ_BEG", "FRQ_MID", "FRQ_END", "VSYS", "DOPP_VTO"):
        if key in row["primary"] and key in row["header"] and row["primary"][key] != row["header"][key]:
            row["reasons"].append(f"HDU 0 {key} disagrees with HDU 1")


# RT4TUNE v1 is a fixed-width, non-spectral provenance table. Validate
# its layout without materializing its rows or allowing arbitrary HDUs.
_TUNING_LAYOUT = (
    ("HAND", "B"), ("SLOT", "B"), ("BBCID", "J"), ("SCAN", "J"), ("PAIR", "J"), ("PHASE", "B"),
    ("LO1RAW", "D"), ("LO1EFF", "D"), ("BBCFR", "D"), ("FSKY", "D"), ("FVIDEO", "D"),
    ("REST", "D"), ("BW", "D"), ("ROTBIN", "D"), ("SIDE", "4A"),
)


def _valid_extensions(hdus):
    if len(hdus) not in (2, 3):
        return False
    version = hdus[1].read_header().get("RT4TUNE")
    if len(hdus) == 2:
        return version is None
    hdu = hdus[2]
    info = hdu.get_info()
    if (type(version) is not int or version != 1 or hdu.get_exttype() != "BINARY_TBL" or hdu.get_extname() != "RT4TUNE"
            or info["data_start"] - info["header_start"] > 65536
            or info["ncols"] != len(_TUNING_LAYOUT) or not 0 < info["nrows"] <= 262144):
        return False
    header = hdu.read_header()
    return (header["PCOUNT"] == 0 and header["NAXIS1"] == 83
            and all(header.get(f"TUNIT{i}") == "Hz" for i in range(7, 14))
            and all((header.get(f"TTYPE{i}"), header.get(f"TFORM{i}")) == field
                    for i, field in enumerate(_TUNING_LAYOUT, 1)))


def read_observation(directory, path, stage, *, strict=False, upload_limit=None, expected=None):
    row = {"path": path.as_posix(), "reasons": []}
    match = NAME.fullmatch(path.name)
    prefix = match[1] if match else None
    if prefix:
        row["filename_label"] = prefix
    try:
        options = {"limit": upload_limit} if upload_limit else {}
        if expected is not None:
            options["expected"] = expected
        staged = stage_file(directory, path.name, stage, row, **options)
        if upload_limit:
            with staged.open("rb") as stream:
                if stream.read(9) != b"SIMPLE  =" or staged.stat().st_size > upload_limit:
                    raise UploadFormatError("Invalid primary header or expanded size. Choose a complete reduced FITS file.")
        with FITS(str(staged)) as fits:
            if upload_limit and (len(fits) < 2 or fits[1].get_info()["data_start"] > 65536):
                raise UploadFormatError("Expected at most 64 KiB before spectrum data.")
            audit = None
            if strict and not upload_limit:
                audit = []
                row["_audit"] = {"cards": audit, "compressed": staged != stage}
            valid = _valid_extensions(fits)
            if upload_limit and not valid:
                raise UploadFormatError("Expected one spectrum with an optional RT4TUNE v1 table.")
            if not valid:
                row["reasons"].append("Expected a primary HDU and one RT4 spectrum extension")
            if strict and fits[len(fits) - 1].get_info()["data_end"] > staged.stat().st_size:
                raise ValueError("Incomplete FITS data or padding")
            for hdu, field in enumerate(("primary", "header")):
                values = read_cards(fits[hdu], hdu, row["reasons"], audit=audit)
                if values:
                    row[field] = values
            if audit is not None:
                for i in range(2, len(fits)):
                    read_cards(fits[i], i, [], (), audit)
            if upload_limit:
                if fits[len(fits) - 1].get_info()["data_end"] != staged.stat().st_size:
                    raise UploadFormatError("Unexpected trailing FITS data. Check the original file.")
                inspect_upload(fits, row)
            record = FitsSpectrum(str(staged)).to_record()
            if strict:
                row["spectral_sha256"] = spectral_digest(fits[1], record)
                if not upload_limit and prefix and prefix != record.metadata.source_name:
                    row = with_source_frames(fits, row)
        if upload_limit:
            units = record.unit_diagnostics
            row["intensity_unit"] = units.label
            if units.malformed_count or units.conflicting_fallback_count or len(units.declared) > 1:
                row["reasons"].append("Malformed or conflicting amplitude units")
        metadata = record.metadata
        row["mjd_utc"] = float(metadata.mjd)
        row["reasons"].extend(header_issues(row["header"], row.get("primary", {}), metadata, prefix))
    except InputChanged:
        raise
    except UploadFormatError as exc:
        row["reasons"].append(str(exc))
    except FitsLoadError as exc:
        # Keep the failing field and SALSA explanation without temporary paths.
        detail = str(exc).partition(", ")[2].splitlines()[0]
        row["reasons"].append(detail.replace(str(staged), path.name))
    except (OSError, EOFError, ValueError, IndexError, KeyError, TypeError, OverflowError, ZlibError) as exc:
        # A failed staging write or exhausted process must not be published
        # as a collection of invalid observations by a live refresh.
        if strict and isinstance(exc, OSError) and exc.errno and not (
                isinstance(exc, PermissionError) and exc.filename == path.name):
            raise
        hint = ". Check FITS structure, columns and complete block padding." if upload_limit else ""
        row["reasons"].append(f"Unreadable FITS ({type(exc).__name__})" + hint)
    return row


def dataset_id(label, line):
    key = json.dumps([label, line], separators=(",", ":")).encode("ascii")
    return "rt4-v1-" + sha256(key).hexdigest()


def dataset(label, line, rows):
    rows.sort(key=lambda row: (row["mjd_utc"], row["path"]))
    return {
        "dataset_id": dataset_id(label, line),
        "object": label, "physical_source_id": None, "transition": line,
        "observation_count": len(rows),
        "rest_frequencies_hz": sorted({row["header"]["FREQ"] for row in rows}),
        "first_mjd_utc": rows[0]["mjd_utc"], "last_mjd_utc": rows[-1]["mjd_utc"],
        "observations": rows,
    }


def read_sidecar(directory, path, *, expected=None):
    fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        check_input(before, expected)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Flag file is not a regular file")
        raw = stream.read(MAX_FLAG_BYTES + 1)
        digest = sha256(raw)
        # Pin even an oversized sidecar. A reviewed snapshot must never open
        # as unflagged just because its file exceeds the parser limit.
        while block := stream.read(256 * 1024):
            digest.update(block)
        size = stream.tell()
        after = os.fstat(fd)
        check_input(after, expected)
    if before.st_size != size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("Flag file changed during scan")
    return {"path": path.as_posix(), "size_bytes": size, "sha256": digest.hexdigest()}, raw


def associate_flags(datasets, sidecars, labels, issues, *, scope=None):
    """Keep automatic association local to one directory and literal candidate."""
    by_folder = defaultdict(list)
    invalid = set()
    for entry in datasets:
        folders = {Path(row["path"]).parent for row in entry["observations"]}
        if scope:
            folders = {scope(folder) for folder in folders}
        if len(folders) == 1:
            by_folder[next(iter(folders))].append(entry)
        elif folders.intersection(sidecars):
            issues.append({"dataset_id": entry["dataset_id"], "reason": "Members span multiple directories",
                           "paths": sorted(sidecars[p][0]["path"] for p in folders.intersection(sidecars))})

    for parent, (record, raw) in sidecars.items():
        candidates = by_folder[parent]
        if not candidates:
            issues.append({**record, "reason": "No single-directory candidate here"})
            continue
        try:
            names = exclusions(BytesIO(raw))
        except ViewerError as exc:
            issues.append({**record, "reason": str(exc)})
            invalid.update(entry["dataset_id"] for entry in candidates)
            names = set()
        shared = len(candidates) > 1 or len(labels[parent.as_posix()]) > 1
        for entry in candidates:
            basenames = [Path(row["path"]).name for row in entry["observations"]]
            matched = [name for name in basenames if name in names]
            if scope:
                entry["excluded_count"] = len(matched)
            if shared and not matched:
                issues.append({**record, "dataset_id": entry["dataset_id"],
                               "reason": "Shared directory without an exact match for this candidate"})
                continue
            entry["flag_file"] = record
            leftovers = sorted(names.difference(basenames))
            if leftovers or len(matched) == len(basenames):
                issues.append({**record, "dataset_id": entry["dataset_id"], "unmatched": leftovers,
                               "reason": "All observations flagged" if len(matched) == len(basenames)
                               else "Unmatched flag names"})
    return invalid


def group_observations(observations, locations):
    """Reconsider location conflicts across the entire current inventory."""
    groups = defaultdict(list)
    review = []
    for row in observations:
        header = row.get("header", {})
        label = header.get("OBJECT")
        reasons = row["reasons"].copy()
        if len(locations.get(label, ())) > 1:
            reasons.append("OBJECT appears in multiple source directories")
        if reasons:
            review.append({**row, "reasons": reasons})
        else:
            member = row.copy()
            del member["reasons"]
            groups[label, row["identified_transition"]].append(member)
    return [dataset(*key, groups[key]) for key in sorted(groups)], review


def inventory(root, stage):
    registry = load_registry()
    bands = {rule.sub_cat for rule in registry.lines.values()}
    directories = Counter({".": 0})
    auxiliary, skipped, observations = [], [], []
    labels = defaultdict(Counter)
    locations = defaultdict(set)
    copies = defaultdict(list)
    sidecars, flag_issues = {}, []
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for path, kind, value in walk(descriptor):
            if kind == "directory":
                directories[path.as_posix()] = 0
            elif kind == "auxiliary":
                auxiliary.append(path.as_posix())
                if path.name == FLAG_FILENAME:
                    try:
                        sidecars[path.parent] = read_sidecar(value, path)
                    except (OSError, ValueError) as exc:
                        flag_issues.append({"path": path.as_posix(), "reason": str(exc)})
            elif kind == "error":
                skipped.append({"path": path.as_posix(), "reason": value})
            else:
                folder = path.parent.as_posix()
                directories[folder] += 1
                row = read_observation(value, path, stage)
                band = path.parts[1] if len(path.parts) >= 3 else None
                row = registry.classify(row, band)
                observations.append(row)
                if "sha256" in row:
                    copies[row["sha256"]].append(row["path"])
                label = row.get("header", {}).get("OBJECT")
                if isinstance(label, str) and label.strip():
                    labels[folder][label] += 1
                    if band in bands:
                        locations[label].add(path.parts[0])
    finally:
        os.close(descriptor)

    datasets, review = group_observations(observations, locations)
    associate_flags(datasets, sidecars, labels, flag_issues)
    duplicates = [{"sha256": digest, "paths": sorted(paths)}
                  for digest, paths in sorted(copies.items()) if len(paths) > 1]
    summary = {
        "fits_files": len(observations), "auxiliary_files": len(auxiliary),
        "datasets": len(datasets), "candidate_files": len(observations) - len(review),
        "review_files": len(review), "skipped_entries": len(skipped),
        "duplicate_groups": len(duplicates),
        "datasets_with_flags": sum("flag_file" in entry for entry in datasets),
        "flag_review_items": len(flag_issues),
    }
    return {
        "manifest": {"schema": "rt4-archive-pilot-v1", "datasets": datasets,
                     "provenance": dict(PROVENANCE, transitions=registry.document(), transition_digest=registry.digest)},
        "inventory": {"summary": summary, "fits_per_directory": directories,
                      "objects_per_directory": labels, "auxiliary_paths": auxiliary},
        "review": {"files": review, "skipped": skipped, "flag_files": flag_issues,
                   "multiple_labels": {k: v for k, v in labels.items() if len(v) > 1},
                   "multiple_locations": {k: sorted(v) for k, v in locations.items() if len(v) > 1}},
        "copies": duplicates,
    }


def run(root, output):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("--root must be a directory, not a symlink")
    root = root.resolve(strict=True)
    output = output.parent.resolve(strict=True) / output.name
    if output.is_relative_to(root):
        raise ValueError("Reports must be outside --root")
    # Exclusive directory creation also prevents overwriting hard links to inputs.
    output.mkdir(mode=0o700)
    with TemporaryDirectory(dir=output) as scratch:
        reports = inventory(root, Path(scratch) / "observation.fits")
    for name, report in reports.items():
        with (output / f"{name}.json").open("x", encoding="utf-8") as file:
            json.dump(report, file, sort_keys=True, indent=2, allow_nan=False)
            file.write("\n")
    with (output / "datasets.csv").open("x", encoding="utf-8", newline="") as file:
        fields = ["object", "transition", "observation_count", "first_mjd_utc", "last_mjd_utc", "dataset_id"]
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(reports["manifest"]["datasets"])
    return reports["inventory"]["summary"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True, help="Reduced FITS tree (read only)")
    parser.add_argument("--dry-run", action="store_true", required=True, help="Only produce candidate reports")
    parser.add_argument("--output-dir", type=Path, default=Path("rt4-archive-pilot"),
                        help="New directory outside the tree (default: rt4-archive-pilot)")
    args = parser.parse_args(argv)
    try:
        summary = run(args.root, args.output_dir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
