"""Reproduce the A.3.5 identity risks on disposable inputs, without modifying an index."""

import csv
from hashlib import sha256
import json
from shutil import copyfile
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from audit_archive_object_conflicts import CONFLICT, audit, coordinate_check
from rt4_online import archive, archive_live, archive_matching, archive_write
from rt4_online.archive_pilot import group_observations
from rt4_online.archive_sources import History
from rt4_online.datasets import ViewerError
from rt4_online.transitions import load_registry
from test_archive_collections import variant
from test_archive_import import Client
from test_archive_live import KEY, document, tree
from test_archive_replacement import app
from test_transitions import M, X_CARDS, X_KEY


FIRST = "45.467+0.053"
SECOND = "45.473+0.134"


def run(root, name="result.csv"):
    output = root.parent / name
    report = audit(root, root.parent, output)
    with output.open() as stream:
        return report, list(csv.DictReader(stream))


def test_same_transition_shared_names_exact_flags_and_repeatability(tmp_path):
    root = tmp_path / "input"
    a = variant(root / FIRST / "m_band/shared.fits", "g45p47")
    b = root / SECOND / "m_band/shared.fits"
    b.parent.mkdir(parents=True)
    copyfile(a, b)
    variant(a.parent / "control.fits", "g45p467", 1)
    (a.parent / "flagged_obs.dat").write_bytes(b"old/shared.fits\r\nunknown.fits\n")
    (b.parent / "flagged_obs.dat").write_bytes(b"other.fits\n")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    report, rows = run(root)
    assert report["paths"] == 2 and report["distinct_hashes"] == report["distinct_spectra"] == 1
    assert report["scenarios"]["current"]["eligible"] == 1
    assert report["scenarios"]["scoped"] == dict(eligible=3, excluded=1, active=2, datasets=3, collections=2)
    assert report["scenarios"]["distinct_legacy_keys"] == 1
    merged, = report["scenarios"]["removal_only"]
    assert merged["paths"] == 2 and not merged["survives_flags"]
    assert [r["scoped_flag"] for r in rows] == ["excluded", "no basename match"]
    for row, peer in zip(rows, reversed(rows), strict=True):
        assert row["current_flag"].startswith("unavailable")
        assert row["same_transition_conflict"] == "True" and row["review_reasons"] == CONFLICT
        for key in ("original", "spectral", "utc_mjd", "replacement", "basename"):
            assert row[key + "_peers"] == peer["path"]
    assert run(root, "repeat.csv") == (report, rows)
    assert (tmp_path / "result.csv").read_bytes() == (tmp_path / "repeat.csv").read_bytes()
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_global_veto_across_different_transitions(tmp_path):
    root = tmp_path / "input"
    variant(root / FIRST / "m_band/m.fits", "cepa")
    variant(root / SECOND / "x_band/x.fits", "cepa", **X_CARDS)
    report, rows = run(root)
    assert report["scenarios"]["current"]["datasets"] == 0
    assert report["scenarios"]["distinct_legacy_keys"] == 2
    assert {r["same_transition_conflict"] for r in rows} == {"False"}
    assert all(r["utc_mjd_peers"] and not r["replacement_peers"] for r in rows)
    assert KEY != X_KEY


def test_independent_blockers_and_diagnostics(tmp_path):
    root = tmp_path / "input"
    variant(root / FIRST / "m_band/other_123456.fits", "cepa", MOLECULE="UNKNOWN")
    variant(root / SECOND / "m_band/misplaced.fits", "cepa", 1, **X_CARDS)
    variant(root / SECOND / "m_band/contradiction.fits", "cepa", 2, RESTFREQ=123)
    report, rows = run(root)
    assert report["scenarios"]["scoped"]["eligible"] == 1
    assert report["scenarios"]["unresolved_after_scoping"] == 2
    good, bad, misplaced = rows
    assert good["prefix"] == "other" and "Filename label" in good["diagnostics"]
    assert "Historical MOLECULE" in good["diagnostics"] and good["transition"] == M
    assert "RESTFREQ" in bad["review_reasons"] and "Expected x_band" in misplaced["review_reasons"]
    assert good["scoped_flag"] == "no sidecar" and bad["scoped_flag"] == misplaced["scoped_flag"] == "unavailable"


def test_invalid_sidecar_never_means_unflagged(tmp_path):
    root = tmp_path / "input"
    a = variant(root / FIRST / "m_band/one.fits", "cepa")
    variant(root / SECOND / "m_band/two.fits", "cepa", 1)
    (a.parent / "flagged_obs.dat").write_bytes(b"one.fits\x00")
    report, rows = run(root)
    assert rows[0]["scoped_flag"] == "unavailable" and rows[0]["flag_sha256"]
    assert report["scenarios"]["scoped"]["eligible"] == 1
    assert report["scenarios"]["scoped_flag_issues"]


def test_no_frame_inference_or_sexagesimal_repair(tmp_path):
    root = tmp_path / "input"
    variant(root / "183.721-3.661/m_band/first.fits", "hh4", SRC_RA="05h39m60s")
    variant(root / "183.721-3.662/m_band/next.fits", "hh4", 1)
    report, rows = run(root)
    assert rows[0]["HDU1_SRC_RA"] == "05h39m60s" and "out of range" in rows[0]["coordinate_evidence"]
    assert "Frame unavailable" in rows[1]["coordinate_evidence"] and rows[1]["HDU1_EQUINOX"]
    assert "Contradictory" in coordinate_check([{"RADECSYS": "FK4"}, {"RADESYS": "FK5"}])
    assert report["scenarios"]["scoped"]["collections"] == 2
    assert report["scenarios"]["reviewed_hh4_link_collections"] == 1
    assert len(report["scenarios"]["reviewed_separate"]["evidence"]) == 2


def test_location_veto_removal_aliased_allowlist_but_writes_still_blocked(tmp_path):
    root, index = tmp_path / "input", tmp_path / "index.zip"
    band = root / FIRST / "m_band"
    variant(band / "a.fits", "cepa")
    variant(band / "b.fits", "cepa", 1)
    archive_live.refresh(root, index)
    original = document(index, "datasets/" + KEY)
    old_hash = archive.entry_sha256(original)
    copyfile(index, index.with_name(index.name + ".history"))
    second = variant(root / SECOND / "m_band/another.fits", "cepa", MOLECULE="UNKNOWN")
    archive_live.refresh(root, index)
    site = archive_live.LiveArchive(root, index, [KEY])
    assert not site.snapshot()[0]
    reg = load_registry()
    history = History(index, {}, reg)
    assert history.bands[KEY] == str(band.relative_to(root))
    assert str(second.relative_to(root)) not in history.digests[KEY]

    # Remove just the location evidence in memory. An old single ID would select both directories.
    cache = document(index, "cache")
    classified = [reg.classify(item["row"], "m_band") for item in cache.values()]
    (merged,), rejected = group_observations(classified, {})
    assert not rejected and merged["dataset_id"] == KEY and merged["observation_count"] == 3
    assert archive.entry_sha256(merged) != old_hash
    choice = archive.approved_dataset(root, merged, {}, registry=reg)
    assert len(archive.select_archive({KEY: choice}, [KEY]).members) == 3
    assert choice.collection_key is None and archive_matching.destination(choice) is None
    with ZipFile(index) as zipped:
        inventory = archive_matching.Inventory(site, {KEY: choice}, site.version,
                                               archive_live.ZipEvidence(zipped, root), replacements=True)
    sample = cache[str(second.relative_to(root))]["row"]
    staged = dict(sample, path="new.fits", sha256="0" * 64)
    (row,), _ = inventory.classify({"incoming": staged}, {})
    assert row["status"] == "Possible re-reduction" and "multiple source directories" in str(row["blockers"])
    assert inventory.occurrences[archive_matching.identity(reg.classify(sample))] == 2
    assert "destination" not in row
    today = dict(staged, mjd_utc=61000., header=dict(staged["header"], **{"DATE-OBS": "2025-11-21T00:00:00"}))
    (fresh,), _ = inventory.classify({"incoming": today}, {})
    assert fresh["status"] == "Ambiguous" and "destination" not in fresh
    # Even an otherwise unique exact time (b.fits) must not offer a replacement.
    unique = cache[str((band / "b.fits").relative_to(root))]["row"]
    (replacement,), _ = inventory.classify({"incoming": dict(unique, path="new.fits", sha256="1" * 64)}, {})
    assert replacement["status"] != "Replacement available" and "destination" not in replacement

    # Simulate the would-be ZIP read in memory. The flag writer independently checks the location.
    info = document(index)
    group = band.relative_to(root)
    info["datasets"][KEY] = {"band": str(group)}
    stub = SimpleNamespace(read=lambda name: json.dumps(merged))
    with pytest.raises(ViewerError, match="membership"):
        archive_write.validate_selection(stub, info, site, choice, group)
    assert second.read_bytes() and not (second.parent / "flagged_obs.dat").exists()


def test_live_review_refuses_unroutable_addition_and_exact_time_replacement(tree, app, tmp_path):
    root, index, band = tree
    variant(root / SECOND / "m_band/second.fits", "cepa", 2)
    archive_live.refresh(root, index)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    snapshot = index.read_bytes()
    user = Client(app)
    new = user.add(variant(tmp_path / "new.fits", "cepa", 3))
    changed = user.add(variant(tmp_path / "revised.fits", "cepa", 1, MOLECULE="UNKNOWN"))
    addition, replacement = user.review()
    assert addition["status"] == "Ambiguous" and replacement["status"] == "Possible re-reduction"
    assert all("destination" not in row and row["blockers"] for row in (addition, replacement))
    assert user.confirm(new).status_code == 422
    assert user.confirm(changed, confirm="replace").status_code == 422
    assert snapshot == index.read_bytes()
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert not (tmp_path / "index.zip.versions").exists()


def test_refuse_unsafe_output_and_ignore_linked_inputs(tmp_path):
    root = tmp_path / "input"
    a = variant(root / FIRST / "m_band/a.fits", "cepa")
    (a.parent / "alias.fits").symlink_to(a)
    out = tmp_path / "outside.csv"
    with pytest.raises(ValueError, match="outside"):
        audit(root, root, out)
    with pytest.raises(ValueError, match="outside"):
        audit(root, tmp_path, root / "report.csv")
    out.symlink_to(a)
    digest = sha256(a.read_bytes()).digest()
    with pytest.raises(ValueError):
        audit(root, tmp_path, out)
    report, rows = run(root)
    assert not rows and report["fits"] == report["skipped"] == 1
    assert sha256(a.read_bytes()).digest() == digest
