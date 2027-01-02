"""B5.5 work bounds and integrity on private, disposable archive trees."""

import json
import shutil
import sqlite3

import pytest

from rt4_online import (archive_db as store, archive_delta as delta, archive_live as live,
                        archive_shadow as shadow, archive_summaries as summaries, molecule,
                        shadow_validation as validation, transitions)
from rt4_online.archive_schema import DatabaseError
from test_archive_collections import variant
from test_archive_delta import cli, equivalent, independent
from test_archive_shadow import committed, rows, site as site
from test_viewer import SAMPLES


def unrelated(root):
    return variant(root / "107.29+5.64/m_band/keep.fits", "untouched")


def trace_reads(monkeypatch, statements):
    connect = sqlite3.connect

    def trace(*args, **kwargs):
        db = connect(*args, **kwargs)
        if args[0] != ":memory:":
            db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace)


def test_restart_and_read_only_noop(site, monkeypatch):
    state, root, band = site
    unrelated(root)
    (band / "bad.fits").write_bytes(b"bad")
    before = shadow.build(state, root)
    result = json.loads(cli().stdout)
    assert result["generation"] == before["generation"] and result["validation"] == "certified"
    assert result["files"] == before["files"] and result["digest"] == before["digest"]
    assert result["scope"] == result["loaded"] == result["reclassified"] == result["audited"] == 0

    def unexpected(*args, **kwargs):
        pytest.fail("no-op executed archive work")

    for obj, attr in [(delta, "decoded"), (live, "read_observation"), (molecule, "diagnose"),
                      (transitions.Registry, "classify"), (summaries, "build_summaries"),
                      (validation, "records"), (store, "verify_contents"), (delta.Delta, "apply")]:
        monkeypatch.setattr(obj, attr, unexpected)
    statements = []
    trace_reads(monkeypatch, statements)
    after = shadow.refresh(state, root)
    assert not after["published"] and not after["scan"]["scanned"]
    assert not any(q.strip().upper().startswith(("BEGIN IMMEDIATE", "INSERT", "DELETE", "UPDATE"))
                   or "FROM physical_file" in q or "FROM observation" in q for q in statements)


def test_scoped_queries_classification_and_diagnosis(site, monkeypatch):
    state, root, band = site
    unrelated(root)
    shadow.build(state, root)
    shutil.copyfile(SAMPLES[2], band / "new.fits")
    statements, loaded, classified, diagnoses, decoded = [], [], [], [], []

    def spy(obj, name, log, extract):
        method = getattr(obj, name)

        def observed(*args, **kwargs):
            log.append(extract(*args))
            return method(*args, **kwargs)
        local.setattr(obj, name, observed)

    with monkeypatch.context() as local:
        trace_reads(local, statements)
        spy(delta, "decoded", loaded, lambda name, *_: name)
        spy(transitions.Registry, "classify", classified, lambda _, row, *a: row["path"])
        spy(molecule, "diagnose", diagnoses, lambda cards, *_: cards)
        spy(live, "read_observation", decoded, lambda _, path, *a: path.name)
        result = shadow.refresh(state, root)
    assert result["scope"] == 1 and result["loaded"] == len(loaded) == 2
    assert len(set(classified)) == result["reclassified"] == 3
    assert all("keep.fits" not in name for name in loaded + classified)
    assert result["audited"] == len(diagnoses) == result["summaries"] == 1 and decoded == ["new.fits"]
    assert not any("keep.fits" in q for q in statements)
    with store.connection(state / "db/archive.db") as db:
        queries = [q for q in statements if q.startswith("SELECT t.* FROM")]
        assert any("physical_file" in q for q in queries)
        for q in queries:
            plan = list(db.execute("EXPLAIN QUERY PLAN " + q))
            assert not any(detail.startswith("SCAN t") for *_, detail in plan), (q, plan)
    independent(state, root, result)
    (band / "new.fits").unlink()
    result = equivalent(state, root, decoded=0)
    assert result["loaded"] == 3 and result["audited"] == 0
    (band / "flagged_obs.dat").write_text("0.fits\n")
    result = equivalent(state, root, decoded=0)
    assert result["loaded"] == result["audited"] == 2 and result["summaries"] == 1


def test_audit_ambiguity_and_cross_directory_first_evidence(site):
    state, root, band = site
    other = unrelated(root)
    early = other.parent / "bad.fits"
    late = band / "bad.fits"
    for p in (early, late):
        p.write_bytes(b"same unreadable data")
    shadow.build(state, root)
    duplicate = band / "copy.fits"
    shutil.copyfile(band / "0.fits", duplicate)
    inserted = equivalent(state, root, decoded=1)
    assert inserted["scope"] == 1 and inserted["audited"] == 2
    duplicate.unlink()
    assert equivalent(state, root, decoded=0)["audited"] == 1
    early.unlink()
    report = equivalent(state, root, decoded=0)
    assert report["scope"] == 2 and "object_or_duplicate" in report["invalidation"]
    assert not rows(state, "SELECT path FROM finding WHERE reason='identical_bytes'")


@pytest.mark.parametrize("ambiguous", [False, True])
def test_review_survives_unrelated_refresh_and_root_skip_disappears(site, ambiguous):
    state, root, band = site
    other = unrelated(root)
    if ambiguous:
        (band / "night").mkdir()
        (band / "0.fits").rename(band / "night/0.fits")
        (band / "night/flagged_obs.dat").write_text("0.fits\n")
        (band / "flagged_obs.dat").write_text("1.fits\n")
    else:
        (band / "flagged_obs.dat").write_bytes(b"\xff")
    skip = root / "skip.fits"
    skip.symlink_to(other)
    before = shadow.build(state, root)
    shutil.copyfile(other, other.parent / "new.fits")
    report = equivalent(state, root)
    assert report["scope"] == report["loaded"] == 1
    for field in ("flag_review_items", "withheld_datasets", "skipped_entries"):
        assert report["scan"][field] == before["scan"][field] > 0
        assert shadow.refresh(state, root)["scan"][field] == before["scan"][field]
    skip.unlink()
    assert equivalent(state, root)["scan"]["skipped_entries"] == 0


@pytest.mark.parametrize("inside", [True, False])
def test_same_generation_corruption_refused(site, inside, monkeypatch):
    state, root, band = site
    other = unrelated(root)
    token = shadow.build(state, root)["generation"]
    shutil.copyfile(SAMPLES[2], band / "new.fits")
    target = (band / "0.fits" if inside else other).relative_to(root)
    if not inside:
        # Even with identical metadata and token the changed image must fail.
        frozen = validation.stamp(state / "db/archive.db")
        monkeypatch.setattr(validation, "stamp", lambda _: frozen)
    with store.connection(state / "db/archive.db", writable=True) as db:
        db.execute("UPDATE physical_file SET cards_json='{}' WHERE path=?", (str(target),))
    for action in (shadow.refresh, lambda *args: store.operate("verify", *args)):
        with pytest.raises(DatabaseError, match="DB_INVALID_BASE"):
            action(state, root)
    assert rows(state, "SELECT token FROM generation") == [(token,)]


def test_lost_certificate_and_invalid_proof(site):
    state, root, _ = site
    initial = shadow.build(state, root)
    path = state / "db/archive.db"
    cert = validation.certificate(path)
    for corrupt in (False, True):
        if corrupt:
            cert.write_bytes(b"incomplete")
        else:
            cert.unlink()
        checked = shadow.refresh(state, root)
        assert not checked["published"] and checked["validation"] == "full"
        assert checked["generation"] == initial["generation"]
        assert shadow.refresh(state, root)["validation"] == "certified"
    assert store.operate("verify", state, root)["projection"] == "verified"
    with store.connection(path, writable=True) as db:
        db.execute("""UPDATE generation SET validation_json='{"format":3}'""")
    with pytest.raises(DatabaseError, match="DB_INVALID_BASE"):
        shadow.refresh(state, root)


@pytest.mark.parametrize("external", [False, True])
def test_change_outside_staged_paths(site, monkeypatch, external):
    state, root, band = site
    other = unrelated(root)
    shadow.build(state, root)
    before = committed(state)
    shutil.copyfile(SAMPLES[2], band / "new.fits")
    original = delta.Delta.apply

    def interfere(self, db):
        original(self, db)
        if external:
            other.touch()
        else:
            db.execute("UPDATE physical_file SET cards_json='{}' WHERE basename='keep.fits'")

    monkeypatch.setattr(delta.Delta, "apply", interfere)
    with pytest.raises(DatabaseError, match="DB_STALE" if external else "DB_INVALID_DELTA"):
        shadow.refresh(state, root)
    assert committed(state) == before


def test_certificate_failure_after_commit_requires_full_recheck(site, monkeypatch):
    state, root, band = site
    shadow.build(state, root)
    shutil.copyfile(SAMPLES[2], band / "new.fits")

    def fail(*args):
        raise OSError("no space for optional certificate")

    with monkeypatch.context() as local:
        local.setattr(validation, "remember", fail)
        changed = shadow.refresh(state, root)
        assert changed["published"] and changed["certificate"] == "unavailable"
    retry = shadow.refresh(state, root)
    assert retry["validation"] == "full" and retry["generation"] == changed["generation"]


def test_audit_policy_invalidation(site, monkeypatch):
    state, root, _ = site
    unrelated(root)
    shadow.build(state, root)
    monkeypatch.setattr(molecule, "SCHEMA", "changed-audit-policy")
    report = shadow.refresh(state, root)
    assert report["scope"] == "archive" and "registry_or_policy" in report["invalidation"]
    assert report["audited"] == report["loaded"] == 3 and not report["scan"]["scanned"]
    independent(state, root, report)
