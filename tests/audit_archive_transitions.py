"""Reconcile an A.3.3 baseline and two frequency-identified ZIPs from one read-only tree."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum
import numpy as np

from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS, matrix_data, native_map_data, spectrum_data
from rt4_online.archive import select_archive
from rt4_online.archive_pilot import REST_KEYS
from rt4_online.datasets import ViewerError, load_dataset
from rt4_online.flags import ArchiveFlags
from rt4_online.transitions import published_registry
from audit_archive_filenames import inventory
from test_archive import open_request


def reconcile(root, before, migrated, cold):
    old, rejected, old_flags, baseline = inventory(root, before)
    current, review, flags, info = inventory(root, migrated)
    with ZipFile(before) as prior, ZipFile(migrated) as upgraded, ZipFile(cold) as fresh:
        assert set(upgraded.namelist()) == set(fresh.namelist())
        for name in upgraded.namelist():
            if name != "index.json":
                assert upgraded.read(name) == fresh.read(name), name
        cold_info = json.loads(fresh.read("index.json"))
        for key in ("stats", "generated_utc"):
            del cold_info[key]
        assert cold_info == {k: info[k] for k in info if k not in ("stats", "generated_utc")}
        assert prior.read("cache.json") == upgraded.read("cache.json")
        assert baseline["transition_digest"] == info["transition_digest"]
        assert baseline["auxiliary"]["flags"] == info["auxiliary"]["flags"]
        for key in baseline["datasets"]:
            name = f"datasets/{key}.json"
            previous = json.loads(prior.read(name))
            now = json.loads(upgraded.read(name))
            assert (previous["object"], previous["transition"]) == (now["object"], now["transition"])
            assert {r["path"] for r in previous["observations"]} <= {r["path"] for r in now["observations"]}
    assert old.keys() <= current.keys() and flags.intersection(old) == old_flags
    assert all(row.items() <= current[path].items() for path, row in old.items())
    affected = {path: row for path, row in rejected.items() if any(
        reason.startswith("FREQ outside configured range") for reason in row["reasons"])}
    recovered = current.keys() - old.keys()
    assert recovered <= affected.keys() and rejected.keys() == recovered | review.keys()
    for path in rejected.keys() - affected.keys():
        assert review[path]["reasons"] == rejected[path]["reasons"]
    expanded = [current_key for current_key, prior in baseline["datasets"].items()
                if info["datasets"][current_key]["observation_count"] > prior["observation_count"]]
    print("New datasets", [info["datasets"][k] for k in sorted(info["datasets"].keys() - baseline["datasets"].keys())])
    print("Expanded", len(expanded), "unchanged", len(baseline["datasets"]) - len(expanded))
    print("Recovered", len(recovered), "flagged", len(flags - old_flags))
    return affected, recovered, {**current, **review}, flags, published_registry(info)


def verify_member(member, row, dataset, oid):
    """Compare the live loader with direct original bytes and independent SALSA reads."""
    path = member.root / member.path
    assert sha256(path.read_bytes()).hexdigest() == member.sha256 == row["sha256"]
    direct = FitsSpectrum(str(path))
    actual = dataset.spectrum(oid)
    header = row["header"]
    assert actual.fits_original_fname == path.name
    assert actual.sourcename == header["OBJECT"] == direct.sourcename
    assert actual.get_header_data()["Molecule"] == header["MOLECULE"] == direct.get_header_data()["Molecule"]
    assert actual.mjd == direct.mjd == row["mjd_utc"]
    assert actual.isotime == direct.isotime == header["DATE-OBS"]
    assert actual._rest_frequency_hz == direct._rest_frequency_hz == header["FREQ"] == row["rest_frequency_hz"]
    assert actual._unit_declarations == direct._unit_declarations
    result = spectrum_data(dataset, oid)
    assert result["metadata"]["Original MOLECULE"] == header["MOLECULE"]
    assert result["metadata"]["Identified transition"] == dataset.archive_transition == row["identified_transition"]
    assert result["metadata"]["Archive registry SHA-256"] == row["transition_digest"]
    np.testing.assert_array_equal(result["velocity"], direct.velocity_table)
    for pol, field in SAMPLE_ARRAYS.items():
        native = getattr(direct, field)
        samples = result["amplitude"][pol]
        assert samples.dtype == native.dtype and samples.size == direct.velocity_table.size
        np.testing.assert_array_equal(np.isnan(samples), np.isnan(native))
        np.testing.assert_array_equal(samples, native)
    return direct.velocity_table.size


def check(operation, dataset):
    try:
        operation(dataset, "I")
    except ViewerError as error:
        return error.code
    return "ok"


def velocity_offset(dataset):
    """Largest absolute channel-center difference from the first active epoch, in km/s."""
    first = dataset._spectra[0].velocity_table
    return max(float(np.max(np.abs(s.velocity_table - first))) for s in dataset._spectra)


def collections(root, index, affected, recovered, records, flagged):
    groups = defaultdict(list)
    settings, subsets = Counter(), Counter()
    checked = set()
    samples = 0
    outcomes, durations = Counter(), []
    with TemporaryDirectory() as work:
        private = copyfile(index, Path(work) / "index.zip")
        app = create_app(config=dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=private, ARCHIVE_ENABLE_ALL=True))
        choices, _ = app.extensions["archive"].snapshot()
        for key, source in choices.items():
            groups[source.collection_key].append(key)
        for group, keys in sorted(groups.items()):
            source = select_archive(choices, keys)
            if not any(str(m.path) in recovered for m in source.members):
                continue
            client = app.test_client()
            client.get("/")
            start = perf_counter()
            response = open_request(client, keys)
            elapsed = perf_counter() - start
            durations.append(elapsed)
            if response.status_code == 200:
                with client.session_transaction() as state:
                    active = app.extensions["workspaces"].current(state["workspace"], None)
                exclusions = active.flags
                dataset = active.dataset
                opened = "ok"
            else:
                # A rejected multi-alias open publishes no viewer revision. Exercise both guards
                # on the very same application loader and archived selection, outside a request.
                assert response.status_code == 422, response.text
                opened = response.json["error"]["code"]
                for key in keys:
                    individual = app.test_client()
                    individual.get("/")
                    assert open_request(individual, key).status_code == 200
                    print("Individual open", choices[key].source_label, "ok")
                with app.extensions["resources"].begin("load") as reservation:
                    original = load_dataset(source.members, reservation=reservation)
                    exclusions = ArchiveFlags.from_archive(original, source, reservation)
                dataset = exclusions.active_dataset()
            physical = check(native_map_data, dataset)
            matrix = check(matrix_data, dataset)
            frequencies = {oid: dataset.spectrum(oid)._rest_frequency_hz for oid in dataset.observation_ids}
            values = tuple(sorted(set(frequencies.values())))
            settings[values] += 1
            offset = velocity_offset(dataset)
            compatible = {}
            for hz in values:
                # Exercise the session-only selection path, retaining every archival exclusion.
                other = {oid for oid, value in frequencies.items() if value != hz}
                selected = exclusions.edited(exclusions.archived | other).active_dataset()
                native, shared = check(native_map_data, selected), check(matrix_data, selected)
                subsets[hz, native, shared] += 1
                compatible[hz] = dict(same_hz_native=native, same_hz_matrix=shared,
                                      same_hz_max_offset_km_s=velocity_offset(selected))
            labels = {s.get_header_data()["Molecule"].strip().casefold() for s in dataset._spectra}
            text_only = len(labels) > 1 and physical == "ok"
            outcomes[opened, physical, matrix, text_only] += 1
            original = exclusions.original
            for member, oid in zip(source.members, original.observation_ids, strict=True):
                path = str(member.path)
                assert (path in flagged) == (oid in exclusions.archived) == (oid not in dataset.observation_ids)
                if path in recovered:
                    samples += verify_member(member, records[path], original, oid)
                    checked.add(path)
                    affected[path].update(collection_open=opened, native_analysis=physical, matrix_analysis=matrix,
                                          previously_text_only=text_only, active_hz=" | ".join(map(str, values)),
                                          max_offset_km_s=offset, **compatible.get(records[path]["rest_frequency_hz"], {}))
            print(group, len(dataset.observation_ids), opened, physical, matrix, f"{elapsed:.4f}s")
    assert checked == recovered
    print("Active Hz", settings, "single-setting results", subsets)
    print("Outcomes", outcomes, "samples per polarization", samples)
    print("Open time, s", sum(durations), "median", median(durations), "max", max(durations))


def audit(root, before, migrated, cold, output):
    if output.resolve().is_relative_to(root.resolve()):
        raise ValueError("Keep the audit output outside the read-only archive.")
    prior, recovered, records, flags, registry = reconcile(root, before, migrated, cold)
    rows = {}
    for path, previous in sorted(prior.items()):
        row = records[path]
        header = row["header"]
        assert header == previous["header"] and row["sha256"] == previous["sha256"]
        line = row["identified_transition"]
        source, band = Path(path).parts[:2]
        details = dict(path=path, directory=source, OBJECT=header["OBJECT"], MOLECULE=header["MOLECULE"])
        with FITS(str(root / path), mode="r") as hdus:
            for i, field in enumerate(("primary", "header")):
                cards = hdus[i].read_header()
                for key in REST_KEYS:
                    assert cards.get(key) == row.get(field, {}).get(key)
                    details[f"HDU{i}_{key}_Hz"] = cards.get(key)
        details.update(identified_transition=line, rest_frequency_hz=row["rest_frequency_hz"],
                       identification_method=row["identification_method"], policy=row["identification_policy"],
                       registry_digest=row["transition_digest"], expected_band=registry.lines[line].sub_cat if line else "",
                       actual_band=band, previous_reasons=" | ".join(previous["reasons"]),
                       status="eligible" if path in recovered else "review", blockers=" | ".join(row.get("reasons", ())),
                       diagnostics=" | ".join(row.get("warnings", ())), archived_flag=path in flags,
                       date_obs_utc=header["DATE-OBS"], mjd_utc=row["mjd_utc"], sha256=row["sha256"],
                       collection_open="", native_analysis="", matrix_analysis="", previously_text_only="",
                       active_hz="", max_offset_km_s="", same_hz_native="", same_hz_matrix="", same_hz_max_offset_km_s="")
        rows[path] = details
    collections(root, migrated, rows, recovered, records, flags)
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=next(iter(rows.values())).keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "before", "migrated", "cold", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    audit(**vars(parser.parse_args()))
