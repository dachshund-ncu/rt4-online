"""Read-only A.3.5 audit. Write a new evidence CSV and print deterministic JSON.

Only an unmodified live refresh in a new private directory publishes a ZIP.
All alternative memberships are in-memory comparisons, never serving indexes.
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import csv
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import os
import re
import sqlite3
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum
import numpy as np

from rt4_online import archive_live as live
from rt4_online.archive import FLAG_FILENAME, approved_dataset, has_text
from rt4_online.archive_matching import destination, identity
from rt4_online.archive_pilot import (NAME, REST_KEYS, dataset_id, group_observations, read_cards,
                                      read_sidecar, stage_file, walk)
from rt4_online.archive_sources import source_coordinates
from rt4_online.archive_write import directory
from rt4_online.flags import exclusions
from rt4_online.transitions import published_registry


CONFLICT = "OBJECT appears in multiple source directories"
POSITION = ("SRC_RA", "SRC_DEC", "EQUINOX", "RADESYS", "RADECSYS")
POINTING = ("AZ", "Z", "EL", "ELEVATION", "RA", "DEC", "OBJRA", "OBJDEC", "RA_PNT", "DEC_PNT")
OBSERVING = ("DATE-OBS", "TIME", "TIMESYS", "MJD-OBS", "TELESCOP", "INSTRUME", "OBSERVER",
             "SCAN_TYP", "SCAN", "SCANID", "SCANNUM", "OBS_ID", "OBSID", "PROJID", "SESSION",
             "ORIGIN", "SOFTWARE", "VERSION")
FIELDS = (*POSITION, *POINTING, *OBSERVING, *REST_KEYS, "OBJECT", "MOLECULE", "VSYS", "FRQ_RANG",
          "FRQ_BEG", "FRQ_MID", "FRQ_END", "DOPP_VTO", "BUNIT", "TUNIT1", "TUNIT2")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def optional_file(base, relative):
    """Read an optional local reference without traversing links or special files."""
    if base is None:
        return None
    parts = Path(relative).parts
    require(parts and not Path(relative).is_absolute() and ".." not in parts, "Unsafe reference path")
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(base, flags)
    try:
        for component in parts[:-1]:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as f:
            require(stat.S_ISREG(os.fstat(f.fileno()).st_mode), "Unsafe reference file")
            return f.read()
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)


def independent(root, cache, info, stage):
    """Enumerate all supported paths and read literal OBJECTs independently of the ZIP."""
    labels, sidecars, lists, unsafe = {}, {}, {}, set()
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        for path, kind, parent in walk(fd, descend=live.layout, strict=True):
            name = str(path)
            if kind == "error" and path.name == FLAG_FILENAME:
                unsafe.add(path.parent)
            if kind not in ("fits", "auxiliary") or not live.supported_path(path, name):
                continue
            if kind == "auxiliary":
                if path.name == FLAG_FILENAME:
                    sidecars[path.parent] = read_sidecar(parent, path)
                elif path.name == "lista":
                    lists[path.parent] = optional_file(root, path).decode("utf-8", errors="replace").splitlines()
                continue
            record = {}
            original = stage_file(parent, path.name, stage, record)
            item = cache.get(name)
            require(item and record["sha256"] == item["row"]["sha256"], f"Missing or changed FITS {name}")
            require(item["stat"] == live.fingerprint(os.stat(path.name, dir_fd=parent, follow_symlinks=False)),
                    f"FITS changed during scan {name}")
            with FITS(str(original), mode="r") as hdus:
                cards = read_cards(hdus[1], 1, [], ("OBJECT",))
            labels[name] = cards.get("OBJECT")
            require(labels[name] == item["row"].get("header", {}).get("OBJECT"), f"OBJECT disagreement {name}")
    finally:
        os.close(fd)
    require(labels.keys() == cache.keys(), "Tree and cache FITS paths differ")
    require({r["path"]: r["sha256"] for r, _ in sidecars.values()} == info["auxiliary"]["flags"],
            "Tree and published sidecars differ")
    locations, counts = defaultdict(set), defaultdict(Counter)
    for name, label in labels.items():
        path = Path(name)
        if has_text(label):
            locations[label].add(path.parts[0])
            for parent in {path.parent, live.band_folder(path)}:
                counts[str(parent)][label] += 1
    conflicts = {label: sorted(dirs) for label, dirs in locations.items() if len(dirs) > 1}
    paths = {name for name, label in labels.items() if label in conflicts}
    return conflicts, paths, counts, sidecars, lists, unsafe


def membership(entries, sidecars):
    members, excluded, collections = {}, set(), set()
    for entry in entries:
        rows = entry["observations"]
        by_band = {live.band_folder(Path(r["path"])) for r in rows}
        require(len(by_band) == 1, "Unexpected mixed-directory membership")
        collections.add((by_band.pop(), entry["transition"]))
        names = set()
        if flag := entry.get("flag_file"):
            record, raw = sidecars[Path(flag["path"]).parent]
            require(record == flag, "Sidecar record mismatch")
            names = exclusions(BytesIO(raw))
        matched = {r["path"] for r in rows if Path(r["path"]).name in names}
        require(len(matched) == entry.get("excluded_count", 0), "Sidecar count mismatch")
        excluded.update(matched)
        for row in rows:
            require(row["path"] not in members, "Duplicate occurrence")
            members[row["path"]] = entry
    totals = dict(eligible=len(members), excluded=len(excluded), active=len(members) - len(excluded),
                  datasets=len(entries), collections=len(collections))
    return members, excluded, totals


def reviewed_model(entries, links):
    """Count hypothetical PI-approved collections. Bind an alias only in its exact storage scope."""
    groups = set()
    evidence = []
    for entry in entries:
        rows = entry["observations"]
        band = live.band_folder(Path(rows[0]["path"]))
        line = entry["transition"]
        scope = (*band.parts, entry["object"], line)
        if scope in links:
            fingerprint = json.dumps(sorted((r["path"], r["sha256"]) for r in rows)).encode()
            evidence.append(dict(scope=scope, paths=len(rows), membership_sha256=sha256(fingerprint).hexdigest()))
        # Local aliases retain their collection unless an explicit comparison joins them.
        groups.add((links.get(scope, band.parts), line))
    require(len(evidence) == len(links), "A hypothetical alias has no matching evidence")
    return dict(collections=len(groups), evidence=evidence)


def projections(root, disputed, registry, cache, baseline, sidecars, counts, unsafe):
    """Only remove the location veto. Replay all other checks including live list association."""
    by_dir = defaultdict(list)
    for name in sorted(disputed):
        folder, band = Path(name).parts[:2]
        by_dir[folder].append(registry.classify(cache[name]["row"], band))
    proposed = []
    for folder, rows in by_dir.items():
        entries, _ = group_observations(rows, {})
        for entry in entries:
            # Tuple keys exist only in this comparison. Real IDs would collide across directories.
            entry["dataset_id"] = (folder, entry["dataset_id"])
            proposed.append(entry)
    issues = []
    relevant = {folder for name in disputed for folder in (Path(name).parent, live.band_folder(Path(name)))}
    local_lists = {p: sidecars[p] for p in sorted(relevant) if p in sidecars}
    scoped = live.live_flags(proposed, local_lists, counts, unsafe, issues)
    public, original_flags, current = membership(baseline, sidecars)
    combined, flags, projected = membership(baseline + scoped, sidecars)
    require(public.keys().isdisjoint(disputed) and flags.intersection(public) == original_flags,
            "Projection changed a published occurrence")
    require(all(combined[name]["dataset_id"] == entry["dataset_id"] for name, entry in public.items()),
            "Projection changed a published ID")
    # Negative control. Exercise the real grouper without the cross-directory evidence.
    naive, _ = group_observations([row for rows in by_dir.values() for row in rows], {})
    admitted = {e["dataset_id"] for e in live.live_flags(naive, local_lists, counts, unsafe, [])}
    risks = []
    for entry in naive:
        choice = approved_dataset(root, entry, {}, registry=registry)
        paths = {r["path"] for r in entry["observations"]}
        risks.append(dict(label=entry["object"], line=entry["transition"], paths=len(paths),
                          survives_flags=entry["dataset_id"] in admitted,
                          folders=sorted({Path(p).parts[0] for p in paths}), location=choice.location,
                          destination=str(destination(choice)) if destination(choice) else None,
                          excluded=entry.get("excluded_count", 0), scoped_exclusions=len(paths & flags)))
    variants = {}
    links = {}
    for label in sorted({e["object"] for e in scoped}):
        parts = [e for e in scoped if e["object"] == label]
        variants[label] = membership(baseline + parts, sidecars)[2]
    for entry in scoped:
        band = live.band_folder(Path(entry["observations"][0]["path"]))
        links[*band.parts, entry["object"], entry["transition"]] = band.parts
    separate = reviewed_model(baseline + scoped, links)
    # A specific question for the PI, never an association applied to the live archive.
    hh4 = [(folder, "m_band", "hh4", "CH3OH 6668") for folder in ("183.721-3.661", "183.721-3.662")]
    linked = None
    if all(key in links for key in hh4):
        joint = links | {key: ("hypothetical shared hh4",) for key in hh4}
        linked = reviewed_model(baseline + scoped, joint)["collections"]
    summary = dict(current=current, scoped=projected, one_label_only=variants, removal_only=risks,
                   reviewed_separate=separate, reviewed_hh4_link_collections=linked,
                   unresolved_after_scoping=len(disputed - combined.keys()),
                   distinct_legacy_keys=len({entry["dataset_id"][1] for entry in scoped}),
                   extra_scopes=len(scoped), scoped_flag_issues=issues)
    return combined, flags, summary


def coordinate_check(headers):
    issues = []
    for i, header in enumerate(headers):
        for key in POSITION:
            if key not in header:
                issues.append(f"HDU{i} missing {key}")
        for key, unit, maximum in (("SRC_RA", "h", 24), ("SRC_DEC", "d", 90)):
            if key not in header:
                continue
            sign = "" if unit == "h" else "[+-]?"
            match = re.fullmatch(sign + r"(\d{1,2})" + unit + r"(\d{1,2})m(\d{1,2}(?:\.\d+)?)s", str(header[key]))
            if not match:
                issues.append(f"HDU{i} unparsed {key}")
                continue
            value, minute, second = map(float, match.groups())
            if (minute >= 60 or second >= 60 or value > maximum
                    or value == maximum and (unit == "h" or minute or second)):
                issues.append(f"HDU{i} out of range {key}")
    for key in (*POSITION, *POINTING):
        if key in headers[0] and key in headers[1] and headers[0][key] != headers[1][key]:
            issues.append(f"Contradictory HDUs {key}")
    position = source_coordinates(dict(primary=headers[0], header=headers[1]), issues)
    if not any(k in h for h in headers for k in ("RADESYS", "RADECSYS")):
        issues.append("Frame unavailable")
    elif position is None:
        issues.append("Unusable frame or coordinates")
    return " | ".join(issues)


def observe(root, row, stage):
    """Only open private snapshots through CFITSIO and SALSA."""
    path = Path(row["path"])
    record = {}
    with directory(root, path.parent) as parent:
        original = stage_file(parent, path.name, stage, record)
    require(record["sha256"] == row["sha256"], f"Changed evidence {path}")
    with FITS(str(original), mode="r") as hdus:
        headers = [read_cards(hdus[i], i, [], FIELDS) for i in (0, 1)]
    h = headers[1]
    result = dict(path=str(path), directory=path.parts[0], band=path.parts[1], filename=path.name,
                  prefix=m[1] if (m := NAME.fullmatch(path.name)) else "", OBJECT=h.get("OBJECT"),
                  transition=row.get("identified_transition"), MOLECULE=h.get("MOLECULE"),
                  rest_hz=row.get("rest_frequency_hz"), utc=h.get("DATE-OBS"), mjd_utc=row.get("mjd_utc"),
                  sha256=row["sha256"], spectral_sha256=row.get("spectral_sha256"),
                  review_reasons=" | ".join(row.get("reasons", ())), diagnostics=" | ".join(row.get("warnings", ())),
                  coordinate_evidence=coordinate_check(headers))
    for i, header in enumerate(headers):
        for key in (*POSITION, *POINTING, *REST_KEYS):
            result[f"HDU{i}_{key}"] = header.get(key)
        result[f"HDU{i}_observing"] = json.dumps({k: header[k] for k in OBSERVING if k in header}, sort_keys=True)
    for key in ("VSYS", "FRQ_RANG", "FRQ_BEG", "FRQ_MID", "FRQ_END", "DOPP_VTO", "BUNIT", "TUNIT1", "TUNIT2"):
        result[key] = h.get(key)
    result.update(channels=None, velocity_min_km_s=None, velocity_max_km_s=None, peak_I_velocity_km_s=None)
    if "mjd_utc" in row:
        spectrum = FitsSpectrum(str(original))
        require(spectrum.mjd == row["mjd_utc"] and spectrum._rest_frequency_hz == h["FREQ"], f"Changed REST/time {path}")
        velocity = spectrum.velocity_table
        result.update(channels=len(velocity), velocity_min_km_s=float(min(velocity)), velocity_max_km_s=float(max(velocity)))
        if np.isfinite(spectrum.i_tab).any():
            result["peak_I_velocity_km_s"] = float(velocity[np.nanargmax(spectrum.i_tab)])
    return result


def references(base):
    """Optional metadata alongside fits_sources. Catalogue matches are hints only."""
    data = optional_file(base, "maser_archive_db.db")
    catalogue = defaultdict(list)
    if data:
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(data)
            db.execute("PRAGMA query_only=ON")
            for key, name, ra, dec, short, v in db.execute(
                    "SELECT id, name, ra, dec, short_name, v_lsr FROM sources ORDER BY id"):
                catalogue[name].append(dict(id=key, ra=ra, dec=dec, short=short, v_lsr=v))
        finally:
            db.close()
    targets = defaultdict(list)
    for name in ("FS_M_05_TMSC.txt", "FS_X_01_md_xband.txt", "FS_M_03_OH.txt", "FS_M_06_OH_6030.txt"):
        lines = optional_file(base, "palantir_lists/" + name) or b""
        for number, line in enumerate(lines.decode(errors="replace").splitlines(), 1):
            values = line.split()
            if len(values) >= 4:
                targets[tuple(values[1:3])].append(f"{name}:{number} {values[0]} {values[3]}")
    return catalogue, targets


def local_matches(row, base, catalogue, targets, lists):
    path = Path(row["path"])
    names = lists.get(path.parent)
    where = [str(n) for n, line in enumerate(names or [], 1) if line == path.name]
    candidates = catalogue.get(row["directory"], [])
    sources = [ref for item in candidates for ref in targets[item["ra"], item["dec"]]]
    row.update(lista_lines=",".join(where) or ("absent" if names is None else "no match"),
               db_by_directory=json.dumps(candidates, sort_keys=True), lists_by_db_coordinates=" | ".join(sources),
               avr_path="", avr_sha256="", avr_object="", avr_position="", avr_pointing="", avr_tuning="",
               avr_utc="", avr_time_check="no same-stem file")
    # Read only same-folder, same-stem legacy products. They are reductions, not observing logs.
    ref = Path("sources") / path.with_suffix(".DAT")
    data = optional_file(base, ref)
    if data is None:
        return
    row.update(avr_path=str(ref), avr_sha256=sha256(data).hexdigest())
    lines = data.decode(errors="replace").splitlines()
    try:
        # RT4SV++ data/observation_io.cpp reads the date from record 5 and UTC from record 14.
        row.update(avr_position=lines[1].strip(), avr_pointing=lines[3].strip(),
                   avr_tuning=lines[10].strip(), avr_object=lines[11].strip())
        hour, minute, second = map(int, lines[13].split()[:3])
        time = datetime.strptime(lines[4].strip(), "%d%m%y").replace(hour=hour, minute=minute, second=second)
        row["avr_utc"] = time.isoformat()
        row["avr_time_check"] = "equal" if row["avr_utc"] == row["utc"] else "different"
    except (ValueError, IndexError):
        row["avr_time_check"] = "unparsed"


def related_products(row, base):
    """Compare separately retained products by folder and epoch token. Never infer lineage."""
    path = Path(row["avr_path"])
    if not path.name.endswith("_AVR.DAT"):
        return
    for folder, suffix in ((".notrot", "norot"), ("", "noedt")):
        other = path.parent / folder / path.name.replace("_AVR.DAT", f"_{suffix}.DAT")
        raw = optional_file(base, other)
        if raw is None:
            continue
        current = optional_file(base, path).splitlines()
        prior = raw.splitlines()
        require(min(len(prior), len(current)) >= 267, f"Short comparison record {other}")
        yield dict(path=str(other), sha256=sha256(raw).hexdigest(),
                   changed_header_records=[n + 1 for n in range(14) if prior[n].split() != current[n].split()],
                   tuning=prior[10].decode().strip(), different_sample_text=prior[17:267] != current[17:267])


def flag_evidence(row, candidate, flags, sidecars):
    path = Path(row["path"])
    parents = {path.parent, live.band_folder(path)}
    evidence = [sidecars[p][0] for p in sorted(parents) if p in sidecars]
    row.update(current_flag="unavailable (review)", flag_files=" | ".join(r["path"] for r in evidence),
               flag_sha256=" | ".join(r["sha256"] for r in evidence), scoped_flag="unavailable")
    if candidate is not None:
        row["scoped_flag"] = ("excluded" if row["path"] in flags else
                              "no basename match" if candidate.get("flag_file") else "no sidecar")


def duplicates(cache, names, records):
    """Look across the entire cache, including published controls and withheld paths."""
    def keys(row):
        return dict(original=row.get("sha256"), spectral=row.get("spectral_sha256"), utc_mjd=row.get("mjd_utc"),
                    replacement=identity(row), basename=Path(row["path"]).name)

    indexes = {}
    for name in sorted(names):
        for kind, value in keys(records[name]).items():
            if value is not None:
                indexes[kind, value] = []
    for name, item in cache.items():
        raw = item["row"]
        # The raw cache intentionally lacks the canonical transition. Only resolve relevant labels.
        row = records.get(name, raw)
        for key in keys(row).items():
            if key in indexes:
                indexes[key].append(name)
    return {name: {kind + "_peers": " | ".join(sorted(set(indexes.get((kind, value), ())) - {name}))
                   for kind, value in keys(records[name]).items()} for name in names}


def timing(row, evidence):
    """Use UTC dates as comparison bins only. Near means up to one hour in either direction."""
    def difference(other):
        return round((other["mjd_utc"] - row["mjd_utc"]) * 86400, 6)

    others = [other for other in evidence if row["path"] != other["path"]
              and row["mjd_utc"] is not None and other["mjd_utc"] is not None]
    across = [other for other in others if row["OBJECT"] == other["OBJECT"]
              and row["directory"] != other["directory"]]
    closest = min(across, key=lambda x: (abs(difference(x)), x["path"]), default=None)
    row["nearest_other_directory"] = closest["path"] if closest else ""
    row["delta_seconds"] = difference(closest) if closest else ""
    row["within_hour"] = " | ".join(f"{o['path']} ({difference(o):+g} s)" for o in others
                                    if abs(difference(o)) <= 3600)


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["directory"], r["band"], r["OBJECT"], r["transition"]].append(r)
    summaries = []
    for key, group in sorted(groups.items(), key=lambda item: str(item[0])):
        times = sorted(r["utc"] for r in group if isinstance(r["utc"], str))
        details = dict(group=key, paths=len(group), first=times[0] if times else None,
                       last=times[-1] if times else None, days=len({t[:10] for t in times}))
        for field in ("HDU1_SRC_RA", "HDU1_SRC_DEC", "VSYS", "FRQ_RANG", "rest_hz", "prefix",
                      "avr_time_check", "avr_object", "diagnostics"):
            details[field] = Counter(str(r[field]) for r in group)
        for field in ("velocity_min_km_s", "velocity_max_km_s", "peak_I_velocity_km_s"):
            values = [r[field] for r in group if r[field] is not None]
            if values:
                details[field] = [min(values), float(np.median(values)), max(values)]
        summaries.append(details)
    return summaries


def analyze(root, index, work, evidence):
    with ZipFile(index) as zipped:
        info = live.metadata(zipped, root)
        registry = published_registry(info)
        review = json.loads(zipped.read("review.json"))
        cache = json.loads(zipped.read("cache.json"))
        baseline = []
        records = {r["path"]: r for r in review["files"]}
        for key, summary in info["datasets"].items():
            entry = json.loads(zipped.read(f"datasets/{key}.json"))
            require(key == entry["dataset_id"] == dataset_id(entry["object"], entry["transition"]), key)
            require(summary["observation_count"] == len(entry["observations"]), key)
            entry["excluded_count"] = summary["excluded_count"]
            baseline.append(entry)
            for row in entry["observations"]:
                registry.verify_member(row, Path(row["path"]).parts[1])
                require(row["path"] not in records, f"Repeated path {row['path']}")
                records[row["path"]] = row

    stage = work / "observation.fits"
    conflicts, disputed, labels, sidecars, lists, unsafe = independent(root, cache, info, stage)
    require(conflicts == review["multiple_locations"], "Disagreement on conflicting directories")
    reviewed = {r["path"] for r in review["files"] if CONFLICT in r["reasons"]}
    require(disputed == reviewed, f"Conflict path difference {sorted(disputed ^ reviewed)}")
    for path in disputed:
        row = records[path]
        raw = registry.classify(cache[path]["row"], Path(path).parts[1])
        require(row == dict(raw, reasons=[*raw["reasons"], CONFLICT]), f"Independent reasons differ {path}")
    members, flags, scenarios = projections(root, disputed, registry, cache, baseline, sidecars, labels, unsafe)
    folders = {d for dirs in conflicts.values() for d in dirs}
    names = sorted(name for name in cache if Path(name).parts[0] in folders)
    for name in names:
        if name not in records:  # e.g. a control scope withheld by an unsafe sidecar
            records[name] = registry.classify(cache[name]["row"], Path(name).parts[1])
    matches = duplicates(cache, names, records)
    catalogue, targets = references(evidence)
    observations, controls = [], {}
    for name in names:
        row = observe(root, records[name], stage)
        row.update(matches[name])
        local_matches(row, evidence, catalogue, targets, lists)
        observations.append(row)
        if name not in disputed:
            controls[name] = {k: row[k] for k in ("OBJECT", "transition", "utc", "sha256", "HDU1_SRC_RA",
                                                   "HDU1_SRC_DEC", "VSYS", "rest_hz", "lista_lines",
                                                   "db_by_directory", "lists_by_db_coordinates",
                                                   "avr_path", "avr_sha256", "avr_object", "avr_time_check")}
            controls[name]["related_products"] = list(related_products(row, evidence))
    results = []
    for row in observations:
        path = row["path"]
        if path in disputed:
            timing(row, observations)
            flag_evidence(row, members.get(path), flags, sidecars)
            row["identification_policy"] = info["identification_policy"]
            row["registry_digest"] = registry.digest
            results.append(row)
    scopes = defaultdict(set)
    for row in results:
        scopes[row["OBJECT"], row["transition"]].add(row["directory"])
    for row in results:
        row["same_transition_conflict"] = bool(row["transition"] and len(scopes[row["OBJECT"], row["transition"]]) > 1)

    cross_list = {}
    for parent, (record, raw) in sidecars.items():
        if parent.parts[0] in folders:
            try:
                listed = exclusions(BytesIO(raw))
            except ValueError:
                continue  # live_flags already records a blocking issue for an invalid list.
            outside = [name for name in names if Path(name).name in listed and not Path(name).is_relative_to(parent)]
            if outside:
                cross_list[record["path"]] = outside

    report = dict(policy=info["identification_policy"], registry_digest=registry.digest, fits=len(cache),
                  review_files=len(review["files"]), skipped=len(review["skipped"]), sidecars=len(sidecars),
                  withheld_datasets=info["stats"]["withheld_datasets"], conflicts=conflicts, paths=len(results),
                  distinct_hashes=len({r["sha256"] for r in results}),
                  distinct_spectra=len({r["spectral_sha256"] for r in results if r["spectral_sha256"]}),
                  review_reasons=Counter(reason for row in review["files"] for reason in row["reasons"]),
                  scenarios=scenarios, groups=summarize(observations), controls=controls,
                  matching_names_outside_list_scope=cross_list,
                  control_peers={r["path"]: matches[r["path"]] for r in observations
                                 if any(matches[r["path"]].values())})
    return results, report


def audit(root, scratch, output, evidence=None):
    """Never use an existing index or journal, follow a directory link, or replace a file."""
    for folder in (root, scratch, output.parent, evidence):
        if folder is not None:
            require(folder.resolve(strict=True) == folder.absolute() and folder.is_dir(), "Use real directories")
    for source in (root, evidence):
        if source is not None:
            require(not any(p.resolve().is_relative_to(source.resolve()) for p in (scratch, output)),
                    "Scratch and output must be outside the input trees")
    require(not output.exists() and not output.is_symlink(), "Choose a new output file")
    with TemporaryDirectory(dir=scratch, prefix="objects-") as directory:
        work = Path(directory)
        index = work / "baseline.zip"
        live.refresh(root, index)
        rows, report = analyze(root.absolute(), index, work, evidence)
        require(not live.refresh(root, index)["published"], "Archive changed during audit")
        with os.fdopen(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600),
                       "w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["path"], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "scratch", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--evidence", type=Path, help="Optional parent with sources/, palantir_lists/ and archive DB")
    print(json.dumps(audit(**vars(parser.parse_args())), indent=2, sort_keys=True, allow_nan=False))
