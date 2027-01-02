"""B4.5 catalogue projection, no observation reads, and isolated recovery."""

from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

from astropy.io import fits
import pytest

from rt4_online import (archive_db as store, archive_live as live, archive_schema as schema,
                        archive_shadow as shadow, archive_sqlite as sql, archive_summaries as summaries,
                        shadow_compare, shadow_reads, shadow_rows)
from rt4_online.archive_schema import DatabaseError
from test_archive_collections import OTHER, variant
from test_archive_database import publish
from test_archive_live import KEY, document, tree
from test_archive_shadow import site
from test_archive_sqlite import pair
from test_transitions import X, X_CARDS, X_KEY, policy


def test_catalogue_projection_and_selected_builder(tree, policy):
    root, index, band = tree
    rules, save = policy
    rules[X]["sub_cat"] = "m_band"
    save()
    for i in range(7):
        variant(band / f"z{i}.fits", "cepa", 1, SRC_RA=1.5, SRC_DEC=2.5,
                FREQ=6668518000, RESTFRQ=6668518000)
    variant(band / "other_123456.fits", "CepA", 1, MOLECULE="UNKNOWN",
            FREQ=6668518070, RESTFRQ=6668518070)
    variant(band / "x.fits", "cepa", **X_CARDS)
    with fits.open(band / "x.fits", mode="update") as hdus:
        for hdu in hdus:
            for field in ("RADESYS", "RADECSYS", "INSTRUME", "TELESCOP"):
                hdu.header.remove(field, ignore_missing=True)
    (band / "bad.fits").write_bytes(b"bad")
    (band / "flagged_obs.dat").write_text("a.fits\na.fits\nx.fits\n")
    reader = pair(tree)
    choices = reader.read().catalogue().choices
    assert set(choices) == {KEY, OTHER, X_KEY}
    item = choices[KEY]
    assert item.count == 9 and item.excluded_count == 1
    assert item.dates == (item.dates[0],) * 5
    assert [name for _, name in item.summary.recent] == [f"z{i}.fits" for i in range(6, 1, -1)]
    assert any((pos.ra, pos.dec, n) == ("1.5", "2.5", 7) for pos, n in item.summary.coordinates)
    assert item.summary.frequencies_hz == (6668518000, 6668518070)
    assert choices[OTHER].filename_mismatches == choices[OTHER].molecule_mismatches == 1
    assert choices[OTHER].excluded_count == 0
    assert choices[X_KEY].count == choices[X_KEY].excluded_count == 1
    assert choices[X_KEY].summary.coordinates[0][0].frame is None
    assert choices[X_KEY].summary.instruments == ()
    entry = document(index, "datasets/" + KEY)
    entry["excluded_count"] = 1
    assert summaries.build_summaries({KEY: entry, OTHER: None}, [KEY]) == {KEY: item}
    # B4 accepts richer headers than the present pilot extracts from FITS.
    for i, row in enumerate(entry["observations"]):
        row["header"].update(TELESCOP="scope", INSTRUME=f"detector-{i % 2}")
    rich = summaries.build_summaries({KEY: entry}, [KEY])[KEY]
    digest, values = summaries.pack(KEY, rich)
    restored = summaries.unpack((KEY, rich.source_label, rich.transition_label, *rich.location, digest, *values))
    assert restored == rich
    assert restored.summary.instruments == ("detector-0", "detector-1")
    assert restored.summary.telescopes == ("scope",)
    assert shadow_compare.compare(index.parent, root)["status"] == "equivalent"
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"


@pytest.mark.parametrize("restricted", [False, True])
def test_cold_catalogue_sql_boundary(tree, monkeypatch, restricted):
    root, index, band = tree
    for i in range(42):
        variant(band / f"{i}.fits", f"alias{i}")
    pair(tree)
    keys = [KEY] if restricted else None
    reader = sql.SQLiteIndex(index.parent, root, keys, enable_all=not restricted)
    tables, trace = set(), []
    connect = sqlite3.connect

    def authorize(action, table, column, *args):
        if action == sqlite3.SQLITE_READ:
            tables.add(table)
            if table in ("membership", "physical_file", "member", "flag_record"):
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def traced(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_authorizer(authorize)
        db.set_trace_callback(trace.append)
        return db

    def fail(*args, **kwargs):
        pytest.fail("unexpected observation or ZIP read")

    monkeypatch.setattr(sqlite3, "connect", traced)
    monkeypatch.setattr(live, "walk", fail)
    monkeypatch.setattr(live, "read_observation", fail)
    monkeypatch.setattr(ZipFile, "read", fail)
    monkeypatch.setattr(summaries, "archive_summary", fail)
    monkeypatch.setattr(sql, "decoded", fail)
    page = reader.read().catalogue()
    assert len(page.choices) == (1 if restricted else 43)
    assert {"dataset", "dataset_summary"} <= tables
    queries = [q for q in trace if "dataset_summary" in q and q.lstrip().startswith("SELECT")]
    assert len(queries) == 2 and all(("json_each" in q) == restricted for q in queries)
    assert not any("cards_json" in q or "validation_json" in q for q in queries)


@pytest.mark.parametrize("damage,error", [
    ("DELETE FROM dataset_summary", "DB_SUMMARY_MISSING"),
    ("UPDATE dataset_summary SET details_json='{'", "DB_SUMMARY_INVALID"),
    ("UPDATE dataset_summary SET excluded_count=0", "DB_SUMMARY_INVALID"),
    ("UPDATE dataset_summary SET dataset_id='lost'", "DB_SUMMARY_ORPHAN"),
])
def test_summary_damage_with_warm_cache(tree, damage, error):
    root, index, band = tree
    reader = pair(tree)
    view = reader.read()
    assert view.catalogue().choices[KEY].excluded_count == 1
    with closing(sqlite3.connect(reader.path, isolation_level=None)) as db:
        db.execute(damage)
    with pytest.raises(DatabaseError, match=error):
        view.catalogue()
    with pytest.raises(DatabaseError, match=error if error != "DB_SUMMARY_ORPHAN" else "DB_FOREIGN_KEYS"):
        store.inspect(reader.path, verify=True)
    assert live.LiveArchive(root, index, [KEY]).read().catalogue().choices[KEY].count == 2


def test_internally_consistent_but_wrong_summary(tree):
    root, index, band = tree
    reader = pair(tree)
    with store.connection(reader.path, writable=True) as db:
        db.execute("UPDATE dataset_summary SET excluded_count=0")
        _, *fields = db.execute(summaries.CATALOGUE).fetchone()
        digest = summaries.digest(*fields[:4], fields[5:])
        db.execute("UPDATE dataset SET summary_digest=?", (digest,))
    audit = shadow_compare.compare(index.parent, root)
    assert audit["status"] == "mismatch"
    assert {"zip_summary", "member_summary", "dataset_summary"} <= audit["mismatches"].keys()
    assert shadow_reads.compare(index.parent, root)["status"] == "mismatch"


def test_invalid_structure_with_matching_digest(tree):
    reader = pair(tree)
    with store.connection(reader.path) as db:
        row = list(db.execute(summaries.CATALOGUE).fetchone())
    for bad in ({"dates": [False]}, {"coordinates": [[["x"], 1]]}, {"recent": []}, {"extra": True}):
        record = row.copy()
        record[-1] = summaries.canonical(dict(json.loads(row[-1]), **bad))
        record[5] = summaries.digest(*record[1:5], record[6:])
        with pytest.raises(DatabaseError, match="DB_SUMMARY_INVALID"):
            summaries.unpack(record)


def test_empty_and_withheld(site):
    state, root, band = site
    for sample in band.glob("*.fits"):
        sample.unlink()
    for withheld in (False, True):
        if withheld:
            variant(band / "new.fits", "cepa")
            (band / "flagged_obs.dat").write_bytes(b"\xff")
        live.refresh(root, state / "index.zip")
        shadow.build(state, root)
        assert not sql.SQLiteIndex(state, root, enable_all=True).read().catalogue().choices
        assert shadow_reads.compare(state, root)["datasets"] == 0


def test_atomic_projection_failure_noop_and_restore(tree, monkeypatch, tmp_path):
    root, index, band = tree
    variant(band / "alias.fits", "CepA")
    reader = pair(tree)
    view = reader.read()
    original = view.catalogue()
    assert not shadow.build(index.parent, root)["published"]
    assert reader.read().generation == view.generation
    backup = tmp_path / "offline" / "db"
    backup.parent.mkdir(mode=0o700)
    image = store.backup(reader.path, backup)
    (band / "flagged_obs.dat").write_text("alias.fits\n")
    install = shadow.install

    def fail(db, candidate):
        install(db, candidate)
        db.execute("DELETE FROM dataset_summary")

    with monkeypatch.context() as patch:
        patch.setattr(shadow, "install", fail)
        with pytest.raises(DatabaseError, match="DB_SHADOW_DATASET_SUMMARY"):
            shadow.build(index.parent, root)
    assert reader.read().catalogue() == original
    assert shadow.build(index.parent, root)["published"]
    with pytest.raises(DatabaseError, match="DB_STALE"):
        view.catalogue()
    current = reader.read().catalogue().choices
    assert (current[KEY].excluded_count, current[OTHER].excluded_count) == (0, 1)
    store.verify_image(backup / store.NAME, store.image_identity(image))
    restored = sql.SQLiteIndex(backup.parent, root, enable_all=True).read()
    assert restored.generation == view.generation and restored.catalogue() == original


def test_interrupted_v2_staging_preserves_v1(tmp_path):
    old, new, root = (tmp_path / name for name in ("b4", "b45", "fits"))
    root.mkdir()
    path = store.location(old, root, create=True)
    store.create_empty(path)
    with store._open(path, writable=True, fresh=True) as db:
        schema.migrate(db, 0, 1, schema.statements(schema.ddl(1)), schema.expected(1))
        publish(db)
    original = path.read_bytes()
    with pytest.raises(DatabaseError, match="DB_UNSUPPORTED_VERSION"):
        store.initialize(old, root)
    code = """
import os, sys
from pathlib import Path
from rt4_online import archive_db as store
def crash(db):
    if db.execute("PRAGMA user_version").fetchone() == (2,):
        os._exit(73)
store.schema.integrity = crash
store.initialize(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    child = subprocess.run([sys.executable, "-c", code, new, root], timeout=15)
    assert child.returncode == 73 and not store.location(new, root).exists()
    assert store.initialize(new, root)["schema_version"] == 2
    assert path.read_bytes() == original
    with store._open(path) as db:
        schema.identity(db, 1)
        assert schema.generation(db)["generation"] == "g1"


def test_builder_cannot_publish_wrong_mask(tree, monkeypatch):
    root, index, band = tree
    reader = pair(tree)
    before = reader.read()

    def wrong(entries, ids):
        result = summaries.build_summaries(entries, ids)
        result[KEY] = replace(result[KEY], excluded_count=0)
        return result

    monkeypatch.setattr(shadow_rows, "build_summaries", wrong)
    with pytest.raises(DatabaseError, match="DB_FLAG_MASK"):
        shadow.build(index.parent, root)
    assert reader.read().generation == before.generation
    assert before.catalogue().choices[KEY].excluded_count == 1
