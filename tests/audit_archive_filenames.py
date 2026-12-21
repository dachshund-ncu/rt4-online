"""Reconcile a pre-A.3.3 live ZIP, its refreshed copy and a cold index of the same tree."""

import argparse
from collections import Counter, defaultdict
import csv
from io import BytesIO
import json
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum
import numpy as np

from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.archive import ArchiveFile, FILENAME_MISMATCH
from rt4_online.flags import exclusions
from science_response import decode
from test_archive import open_request
from test_viewer import dataset_url, mutation


def pattern(label, obj):
    if label.casefold() == obj.casefold():
        return "case"
    if all(re.fullmatch(r"g\d+p\d+", name) for name in (label, obj)):
        if label.startswith(obj) or obj.startswith(label):
            return "coordinate digits added/removed"
        return "coordinate digits changed"
    if label.endswith(obj) or obj.endswith(label):
        return "prefix"
    if label.startswith(obj) or obj.startswith(label):
        return "suffix"
    return "different names"


def position(row):
    return tuple(row["header"].get(k) for k in ("SRC_RA", "SRC_DEC", "EQUINOX"))


def collection(row):
    return (*Path(row["path"]).parts[:2], row["header"]["MOLECULE"])


def inventory(root, path):
    members, flagged = {}, set()
    with ZipFile(path) as archive:
        info = json.loads(archive.read("index.json"))
        assert info["root"] == str(root)
        for key, summary in info["datasets"].items():
            data = json.loads(archive.read(f"datasets/{key}.json"))
            flag = data.get("flag_file")
            names = set()
            if flag:
                original = ArchiveFile(root, Path(flag["path"]), flag["size_bytes"], flag["sha256"])
                names = exclusions(BytesIO(original.verified_bytes()))
            excluded = {r["path"] for r in data["observations"] if Path(r["path"]).name in names}
            assert len(excluded) == summary["excluded_count"]
            flagged.update(excluded)
            for row in data["observations"]:
                assert row["path"] not in members
                members[row["path"]] = row
        report = json.loads(archive.read("review.json"))
        rejected = {row["path"]: row for row in report["files"]}
        assert len(members) + len(rejected) == info["stats"]["fits_files"]
        groups = Counter((s["band"], s["transition"]) for s in info["datasets"].values())
        print(path.name, "eligible", len(members), "flagged", len(flagged), "active", len(members) - len(flagged),
              "datasets", len(info["datasets"]), "collections", len(groups), "aliases", Counter(groups.values()),
              "review", Counter(tuple(r["reasons"]) for r in rejected.values()),
              "sidecars", Counter(item["reason"] for item in report["flag_files"]))
    return members, rejected, flagged, info


def audit(root, before, migrated, cold, output):
    with ZipFile(migrated) as a, ZipFile(cold) as b:
        assert set(a.namelist()) == set(b.namelist())
        for name in a.namelist():
            if name == "index.json":
                left, right = json.loads(a.read(name)), json.loads(b.read(name))
                for key in ("stats", "generated_utc"):
                    del left[key], right[key]
                assert left == right
            else:
                assert a.read(name) == b.read(name), name
    old, prior, excluded, baseline = inventory(root, before)
    current, review, flags, info = inventory(root, migrated)
    assert baseline["transition_digest"] == info["transition_digest"]
    assert baseline["auxiliary"]["flags"] == info["auxiliary"]["flags"]
    assert baseline["datasets"].keys() <= info["datasets"].keys()
    print("Unchanged sidecar digests", len(info["auxiliary"]["flags"]))
    print("Expanded datasets", [(entry["object"], entry["observation_count"], info["datasets"][key]["observation_count"])
                                for key, entry in baseline["datasets"].items() if entry != info["datasets"][key]])
    assert old.keys() <= current.keys() and flags & old.keys() == excluded
    assert all(current[name] == row for name, row in old.items())
    restored = current.keys() - old.keys()
    assert prior.keys() == restored | review.keys()
    affected = defaultdict(list)
    coords, aliases, locations = defaultdict(set), defaultdict(set), defaultdict(set)
    for row in old.values():
        coords[collection(row)].add(position(row))
        aliases[collection(row)].add(row["header"]["OBJECT"])
    for row in (*old.values(), *prior.values()):
        locations[position(row)].add(collection(row)[0])
    frames = Counter()
    for name, previous in prior.items():
        expected = previous.copy()
        if FILENAME_MISMATCH in previous["reasons"]:
            expected["warnings"] = [FILENAME_MISMATCH]
            expected["reasons"] = [r for r in previous["reasons"] if r != FILENAME_MISMATCH]
            key = collection(previous)
            obj = previous["header"]["OBJECT"]
            affected[key, previous["filename_label"], obj, tuple(expected["reasons"])].append(previous)
            original = ArchiveFile(root, Path(name), previous["size_bytes"], previous["sha256"])
            with original._open() as stream, FITS(f"/proc/self/fd/{stream.fileno()}", mode="r") as hdus:
                cards = [hdus[i].read_header() for i in (0, 1)]
                frames[tuple(h.get(k) for h in cards for k in ("RADESYS", "RADECSYS", "EQUINOX"))] += 1
                assert all(cards[0].get(k) == previous.get("primary", {}).get(k)
                           for k in ("SRC_RA", "SRC_DEC", "EQUINOX"))
                assert all(cards[1][k] == previous["header"][k] for k in
                           ("SRC_RA", "SRC_DEC", "EQUINOX", "OBJECT", "MOLECULE", "FREQ", "DATE-OBS"))
        if name in restored:
            assert not expected.pop("reasons") and current[name] == expected
        else:
            assert review[name] == expected
    print("Frames", frames, "recovered", len(restored), "recovered flags", sorted(flags - excluded))
    print("Unparsed", Counter(collection(row)[1] for row in (*old.values(), *prior.values())
                              if "filename_label" not in row))
    counts, matches = Counter(), Counter()
    with output.open("x") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["directory", "band", "MOLECULE", "filename_label", "OBJECT", "prior_eligible_OBJECTs",
                         "pattern", "count", "recovered", "recovered_flagged", "first_UTC", "last_UTC",
                         "SRC_RA SRC_DEC EQUINOX (count)", "prior_eligible_positions", "same_position_count",
                         "same_position_other_directories", "example_filename", "independent_blockers"])
        for (group, prefix, obj, reasons), rows in sorted(affected.items(), key=lambda item: -len(item[1])):
            stamps = sorted(r["header"]["DATE-OBS"] for r in rows)
            positions = Counter(position(r) for r in rows)
            same = sum(n for pos, n in positions.items() if pos in coords[group])
            elsewhere = set().union(*(locations[pos] for pos in positions)) - {group[0]}
            restored_count = sum(r["path"] in restored for r in rows)
            counts[pattern(prefix, obj), bool(reasons)] += len(rows)
            matches[bool(reasons), bool(coords[group]), True] += same
            matches[bool(reasons), bool(coords[group]), False] += len(rows) - same
            writer.writerow([*group, prefix, obj, " | ".join(sorted(aliases[group])), pattern(prefix, obj),
                             len(rows), restored_count, sum(r["path"] in flags for r in rows), stamps[0], stamps[-1],
                             " | ".join(f"{ra} {dec} {eq} ({n})" for (ra, dec, eq), n in positions.items()),
                             " | ".join(f"{ra} {dec} {eq}" for ra, dec, eq in sorted(coords[group])),
                             same, " | ".join(sorted(elsewhere)), Path(rows[0]["path"]).name, " | ".join(reasons)])
    print("Patterns by independent rejection", counts, "positions", matches)
    return current, restored, flags


def verify_science(root, index, current, restored, flagged):
    """Use one session, opening every affected logical collection including its old aliases."""
    with TemporaryDirectory() as work:
        private = copyfile(index, Path(work) / "index.zip")
        app = create_app(config=dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=private, ARCHIVE_ENABLE_ALL=True))
        client = app.test_client()
        client.get("/")
        choices, _ = app.extensions["archive"].snapshot()
        revision = ""
        checked, samples = set(), 0
        groups = {collection(current[name]): [] for name in restored}
        for row in current.values():
            group = collection(row)
            if group in groups:
                groups[group].append(row)
        recovered_flags = restored & flagged
        for group in sorted(groups):
            ids = [key for key, source in choices.items() if source.collection_key == group]
            expected = sorted(groups[group], key=lambda row: (row["mjd_utc"], row["path"]))
            response = open_request(client, ids, revision=revision)
            assert response.status_code == 200, (group, response.text)
            url = dataset_url(client)
            active = [r for r in expected if r["path"] not in flagged]
            data = client.get(url).json
            assert [r["filename"] for r in data["observations"]] == [Path(r["path"]).name for r in active]
            if any(r["path"] in recovered_flags for r in expected):
                # Restore exclusions in memory only, so they too can be checked against SALSA.
                assert mutation(client, url + "/archive-flags").status_code == 200
                data = client.get(dataset_url(client)).json
                active = expected
            revision = data["revision"]
            reference = {}
            for i, (row, obs) in enumerate(zip(active, data["observations"], strict=True)):
                if row["path"] not in restored:
                    continue
                direct = FitsSpectrum(str(root / row["path"]))
                assert obs["mjd"] == direct.mjd == row["mjd_utc"] and obs["utc"] == direct.isotime
                assert obs["source"] == direct.sourcename == row["header"]["OBJECT"]
                assert obs["filename"] == Path(row["path"]).name
                reference[i] = direct
                checked.add(row["path"])
                samples += len(direct.velocity_table)
            for pol, field in SAMPLE_ARRAYS.items():
                with client.get(data["dynamic_url"], query_string=dict(layout="native", pol=pol)) as response:
                    packet = decode(response)["data"]
                assert packet["observation_ids"] == [r["id"] for r in data["observations"]]
                offsets = np.cumsum([0, *packet["channel_counts"]])
                for i, spectrum in reference.items():
                    section = slice(offsets[i], offsets[i + 1])
                    assert packet["mjd"][i] == spectrum.mjd
                    np.testing.assert_array_equal(packet["velocity"][section], spectrum.velocity_table)
                    actual, native = packet["amplitude"][section], getattr(spectrum, field)
                    np.testing.assert_array_equal(np.isnan(actual), np.isnan(native))
                    np.testing.assert_array_equal(actual, native)
            print(group, len(reference), "matched")
        assert checked == restored
        print(len(checked), "recovered observations,", samples, "samples per polarization")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "before", "migrated", "cold", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root, args.before, args.migrated, args.cold, args.output)
    verify_science(args.root, args.migrated, *result)
