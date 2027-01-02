"""B5 uses only temporary archive trees and independent full projections."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

from rt4_online import (archive_db as store, archive_live as live, archive_shadow as shadow,
                        archive_pilot as reader, archive_sqlite as sql, shadow_reads)
from rt4_online.archive_delta import Delta
from rt4_online.archive_schema import DatabaseError
from rt4_online.transitions import registry_path
from test_archive_collections import variant
from test_archive_import import Client
from test_archive_live import tree
from test_archive_replacement import app, change
from test_archive_shadow import committed, rows, site
from test_viewer import SAMPLES


def cli(*args):
    return subprocess.run([sys.executable, "-m", "rt4_online", "index", "refresh", *args],
                          capture_output=True, text=True, timeout=30)


def independent(state, root, report):
    with TemporaryDirectory(dir=state.parent) as tmp:
        other = Path(tmp)
        store.initialize(other, root)
        versions = state / "index.zip.versions"
        if versions.exists():
            shutil.copytree(versions, other / versions.name)
        full = shadow.build(other, root)
        if not versions.exists():
            # History proofs pin the inode of the original in each private state.
            assert full["digest"] == report["digest"]
        assert full["files"] == report["files"]
        for table in shadow.TABLES:
            query = f"SELECT * FROM {table}"
            assert set(rows(state, query)) == set(rows(other, query)), table


def equivalent(state, root, *, decoded=None):
    """Project independently into an empty DB, refresh ZIP, and exercise both readers."""
    report = shadow.refresh(state, root)
    if decoded is not None:
        assert report["scan"]["scanned"] == decoded
    independent(state, root, report)
    live.refresh(root, state / "index.zip")
    assert shadow_reads.compare(state, root)["status"] == "equivalent"
    again = shadow.refresh(state, root)
    assert not again["published"] and report["generation"] == again["generation"]
    assert again["summaries"] == again["affected"] == again["scan"]["scanned"] == 0
    assert not any(sum(v.values()) for v in again["changes"].values())
    return report


def test_transfer_move_replace_restore(site):
    state, root, band = site
    initial = shadow.build(state, root)
    temporary = band / "new.fits.part"
    temporary.write_bytes(b"partial")
    assert equivalent(state, root, decoded=0)["generation"] == initial["generation"]
    shutil.copyfile(SAMPLES[2], temporary)
    target = temporary.rename(band / "new.fits")
    assert equivalent(state, root, decoded=1)["summaries"] == 1
    flag = band / "flagged_obs.dat"
    flag.write_text("new.fits\nnew.fits\n")
    assert equivalent(state, root, decoded=0)["summaries"] == 1
    (band / "night").mkdir()
    target = target.rename(band / "night/moved.fits")
    equivalent(state, root, decoded=1)
    stamp = target.stat()
    shutil.copyfile(SAMPLES[3], temporary)
    os.utime(temporary, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    temporary.replace(target)
    assert equivalent(state, root, decoded=1)["scan"]["modified"] == 1
    saved = target.read_bytes()
    target.unlink()
    equivalent(state, root, decoded=0)
    target.write_bytes(saved)
    equivalent(state, root, decoded=1)
    (band / "night/flagged_obs.dat").write_text("moved.fits\n")
    assert equivalent(state, root, decoded=0)["files"] == {"withheld": 3}
    flag.unlink()
    equivalent(state, root, decoded=0)


def test_location_conflict_review_and_new_source(site):
    state, root, band = site
    shadow.build(state, root)
    other = root / "107.29+5.64/m_band"
    source = variant(other / "external.fits", "external")
    assert equivalent(state, root, decoded=1)["summaries"] == 1
    conflict = other / "conflict.fits"
    shutil.copyfile(SAMPLES[1], conflict)
    assert equivalent(state, root, decoded=1)["files"]["rejected"] == 3
    conflict.unlink()
    assert equivalent(state, root, decoded=0)["files"]["accepted"] == 3
    source.unlink()
    other.rmdir()
    other.parent.rmdir()
    vanished = equivalent(state, root, decoded=0)
    assert vanished["affected"] == 1 and vanished["summaries"] == 0
    (band / "invalid.fits").write_bytes(b"bad")
    variant(band / "other_123456.fits", "CepA", 2, MOLECULE="UNKNOWN")
    variant(band / "confused.fits", "CepA", 2, RESTFREQ=123)
    assert equivalent(state, root, decoded=3)["files"]["rejected"] == 2


def test_shared_flags_and_registry(site, monkeypatch):
    state, root, band = site
    variant(band / "alias.fits", "Alias", 1)
    variant(root / "11.111+2.2/x_band/x.fits", "x", 2, FREQ=12178595000,
            RESTFRQ=12178595000, MOLECULE="CH3OH 12178")
    shadow.build(state, root)
    flag = band / "flagged_obs.dat"
    for content in (b"0.fits\n", b"alias.fits\n", None, b"alias.fits\n", b"\xff", b""):
        if content is None:
            flag.unlink()
        else:
            flag.write_bytes(content)
        result = equivalent(state, root, decoded=0)
        assert result["affected"] == 2
        assert sum(result["scan"]["flag_changes"].values()) == 1
    rules = registry_path()
    old = rules.read_text()
    rules.write_text(old.replace("CH3OH 6668", "alternate 6668"))
    assert equivalent(state, root, decoded=0)["summaries"] == 2
    rules.write_text(old)
    equivalent(state, root, decoded=0)
    monkeypatch.setattr(shadow, "DECODER", "new-reader")
    monkeypatch.setattr(sql, "DECODER", "new-reader")
    assert equivalent(state, root, decoded=4)["summaries"] == 3


def test_change_band_and_transition(site):
    state, root, band = site
    source = variant(band / "epoch.fits", "CepA", 2)
    shadow.build(state, root)
    x = band.parent / "x_band"
    x.mkdir()
    moved = source.rename(x / source.name)
    assert equivalent(state, root, decoded=1)["files"]["rejected"] == 1
    variant(x / "changed.part", "CepA", 2, FREQ=12178595000, RESTFRQ=12178595000,
            MOLECULE="CH3OH 12178").replace(moved)
    assert equivalent(state, root, decoded=1)["files"]["accepted"] == 3
    moved.rename(band / moved.name)
    assert equivalent(state, root, decoded=1)["files"]["rejected"] == 1


def test_first_duplicate_uses_component_order(site):
    state, root, band = site
    shutil.copyfile(SAMPLES[0], band / "a.fits")
    shadow.build(state, root)
    (band / "0").mkdir()
    first = band / "0/a.fits"
    shutil.copyfile(SAMPLES[0], first)
    equivalent(state, root, decoded=1)
    evidence = sql.SQLiteEvidence(sql.SQLiteIndex(state, root, enable_all=True).read())
    head = next(evidence.files())
    assert head.path.endswith("/0/a.fits")
    assert evidence.find("file", head.row["sha256"])[0] == head
    first.unlink()
    equivalent(state, root, decoded=0)


def test_external_changes_between_processes(site):
    state, root, band = site
    assert json.loads(cli().stdout)["error"] == "DB_BUILD_REQUIRED"
    shadow.build(state, root)
    initial = json.loads(cli().stdout)
    assert not initial["published"]
    variant(band / "remote.fits", "remote")
    result = cli()
    assert result.returncode == 0 and str(root) not in result.stdout
    report = json.loads(result.stdout)
    assert report["mode"] == "incremental" and report["base"] == initial["generation"]
    assert report["scan"]["added"] == report["summaries"] == 1
    equivalent(state, root, decoded=0)


def test_sql_writes_are_bounded(site, monkeypatch):
    state, root, band = site
    variant(root / "107.29+5.64/m_band/keep.fits", "untouched")
    shadow.build(state, root)
    statements = []
    connect = sqlite3.connect

    def trace(*args, **kwargs):
        db = connect(*args, **kwargs)
        if args[0] != ":memory:":
            db.set_trace_callback(lambda q: statements.append(q) if q.startswith(("UPDATE", "INSERT", "DELETE")) else None)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace)
    assert not shadow.refresh(state, root)["published"] and not statements
    (band / "flagged_obs.dat").write_text("0.fits\n")
    result = shadow.refresh(state, root)
    assert result["summaries"] == 1 and result["scan"]["scanned"] == 0
    assert result["changes"]["physical_file"]["updated"] == 1
    assert statements and all("untouched" not in q and "keep.fits" not in q for q in statements)
    assert not {"membership", "product_location", "observation"} & {
        q.split()[1 if q.startswith("UPDATE") else 2] for q in statements}
    assert all(" WHERE " in q for q in statements if q.startswith(("DELETE", "UPDATE")) and "generation" not in q)
    assert not any("DELETE FROM dataset_summary" in q for q in statements)


def test_history_reuse_and_external_replacement(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    state = index.parent
    store.initialize(state, root)
    shadow.build(state, root)
    user = Client(app)
    item = user.add(change(tmp_path, sample=True), "a.fits")
    assert user.review()[0]["flagged"]
    assert user.confirm(item, confirm="replace").status_code == 200
    changed = shadow.refresh(state, root)
    assert changed["history_decoded"] == 1
    independent(state, root, changed)
    before = committed(state)
    with monkeypatch.context() as patch:
        for module in (reader, live):
            patch.setattr(module, "read_observation", lambda *a, **k: pytest.fail("unexpected decode"))
        assert shadow.refresh(state, root)["history_decoded"] == 0
    assert shadow.build(state, root)["published"] is False
    assert shadow_reads.compare(state, root)["status"] == "equivalent"
    assert committed(state) == before
    original = next((state / "index.zip.versions").glob("*/*.fits"))
    saved = original.read_bytes()
    original.write_bytes(b"damaged")
    report = shadow.refresh(state, root)
    assert report["history_proofs_removed"] == report["history_decoded"] == 1
    assert report["history_issues"] == {"unverified_history": 1}
    independent(state, root, report)
    assert not shadow.build(state, root)["published"]
    assert shadow_reads.compare(state, root)["status"] == "equivalent"
    original.write_bytes(saved)
    restored = shadow.refresh(state, root)
    assert restored["history_decoded"] == 1 and not restored["history_issues"]
    independent(state, root, restored)
    assert not shadow.build(state, root)["published"]
    shutil.copyfile(SAMPLES[3], band / "a.fits")
    report = shadow.refresh(state, root)
    assert report["history_issues"] == {"unverified_history": 1}
    independent(state, root, report)
    assert not rows(state, "SELECT product_id FROM product WHERE supersedes IS NOT NULL")
    assert not shadow.build(state, root)["published"]
    live.refresh(root, index)
    assert shadow_reads.compare(state, root)["status"] == "equivalent"


@pytest.mark.parametrize("event", [
    "newer", "database", "late", "file", "pending", "flags", "registry", "late_pending", "late_policy",
])
def test_stale_generation_and_inputs(site, event, tmp_path, monkeypatch):
    state, root, band = site
    path = state / "db/archive.db"
    shadow.build(state, root)
    before = committed(state)
    flag = band / "flagged_obs.dat"
    flag.write_text("0.fits\n")
    apply = Delta.apply
    project = shadow.project

    def prepare(*args, **kwargs):
        project(*args, **kwargs)
        if event == "newer":
            with store.connection(path, writable=True) as db:
                db.execute("UPDATE generation SET token='newer'")
        elif event == "database":
            store.backup(path, tmp_path / "replacement")
            (tmp_path / "replacement/archive.db").replace(path)
        elif event == "file":
            shutil.copyfile(SAMPLES[2], band / "0.fits")
        elif event == "pending":
            (state / "index.zip.flags-pending").touch()
        elif event == "flags":
            flag.write_text("1.fits\n")
        elif event == "registry":
            rules = registry_path()
            rules.write_text(rules.read_text() + "\n# late edit")

    def late(self, db):
        apply(self, db)
        if event == "late":
            flag.write_text("1.fits\n")
        elif event == "late_pending":
            (state / "index.zip.import-pending").touch()
        elif event == "late_policy":
            patch.setattr(shadow, "DECODER", "other")

    with monkeypatch.context() as patch:
        patch.setattr(shadow, "project", prepare)
        patch.setattr(Delta, "apply", late)
        with pytest.raises((DatabaseError, live.ArchiveConfigError), match="DB_STALE|DB_CHANGED|Pending archive"):
            shadow.refresh(state, root)
    if event == "newer":
        assert rows(state, "SELECT token FROM generation") == [("newer",)]
        before["generation"] = committed(state)["generation"]
    assert before == committed(state)
    if event == "pending":
        (state / "index.zip.flags-pending").unlink()
    if event == "late_pending":
        (state / "index.zip.import-pending").unlink()
    assert shadow.refresh(state, root)["published"]


def test_unavailable_or_empty(site, tmp_path):
    state, root, band = site
    shadow.build(state, root)
    prior = committed(state)
    saved = root.rename(tmp_path / "saved")
    with pytest.raises(ValueError, match="readable"):
        shadow.refresh(state, root)
    root.mkdir()
    with pytest.raises(DatabaseError, match="DB_ROOT_CHANGED"):
        shadow.refresh(state, root)
    root.rmdir()
    saved.rename(root)
    if os.geteuid() != 0:
        band.chmod(0)
        try:
            with pytest.raises(DatabaseError, match="DB_PERMISSION"):
                shadow.refresh(state, root)
        finally:
            band.chmod(0o700)
    band.rename(tmp_path / "elsewhere")
    with pytest.raises(DatabaseError, match="DB_EMPTY_SCAN"):
        shadow.refresh(state, root)
    assert prior == committed(state)


def test_tampered_or_old_base_requires_explicit_build(site):
    state, root, band = site
    shadow.build(state, root)
    with store.connection(state / "db/archive.db", writable=True) as db:
        db.execute("UPDATE generation SET validation_json='{}'")
    with pytest.raises(DatabaseError, match="DB_BUILD_REQUIRED"):
        shadow.refresh(state, root)
    assert shadow.build(state, root)["published"]
    with store.connection(state / "db/archive.db", writable=True) as db:
        db.execute("UPDATE observation SET time_original='changed'")
    with pytest.raises(DatabaseError, match="DB_INVALID_BASE"):
        shadow.refresh(state, root)


def test_competing_process_and_atomic_readers(site, monkeypatch):
    state, root, band = site
    prior = shadow.build(state, root)
    (band / "flagged_obs.dat").write_text("1.fits\n")
    apply = Delta.apply
    scan = live.scan

    def snapshot():
        return rows(state, "SELECT token, sum(excluded) FROM generation, member")

    def discover(*args, **kwargs):
        assert json.loads(cli().stdout)["error"] == "DB_BUSY"
        assert snapshot() == [(prior["generation"], 0)]
        return scan(*args, **kwargs)

    def publish(self, db):
        apply(self, db)
        assert not db.execute("SELECT token FROM generation").fetchall()
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(snapshot).result(timeout=5) == [(prior["generation"], 0)]

    monkeypatch.setattr(live, "scan", discover)
    monkeypatch.setattr(Delta, "apply", publish)
    result = shadow.refresh(state, root)
    assert result["generation"] != prior["generation"]
    assert snapshot() == [(result["generation"], 1)]


def test_long_reader_timeout_and_retry(site, monkeypatch):
    state, root, band = site
    prior = shadow.build(state, root)
    (band / "flagged_obs.dat").write_text("0.fits\n")
    monkeypatch.setattr(store, "TIMEOUT", 0.05)
    with store.connection(state / "db/archive.db") as db:
        if prior["journal"] == "wal":
            assert shadow.refresh(state, root)["published"]
        else:
            with pytest.raises(DatabaseError, match="DB_BUSY"):
                shadow.refresh(state, root)
        assert db.execute("SELECT token, sum(excluded) FROM generation, member").fetchone() == (prior["generation"], 0)
    assert shadow.refresh(state, root)["published"] == (prior["journal"] == "delete")
    assert rows(state, "SELECT sum(excluded) FROM member") == [(1,)]


def test_sqlite_full(site, monkeypatch):
    state, root, band = site
    shadow.build(state, root)
    prior = committed(state)
    for i in range(40):
        shutil.copyfile(SAMPLES[1], band / f"new-{i}.fits")
    apply = Delta.apply

    def limit(self, db):
        count, = db.execute("PRAGMA page_count").fetchone()
        db.execute(f"PRAGMA max_page_count={count}")
        apply(self, db)

    with monkeypatch.context() as patch:
        patch.setattr(Delta, "apply", limit)
        with pytest.raises(DatabaseError, match="DB_NO_SPACE"):
            shadow.refresh(state, root)
    assert committed(state) == prior
    assert shadow.refresh(state, root)["scan"]["added"] == 40


@pytest.mark.parametrize("stage", ["before", "during", "committed"])
def test_interrupted_publication(site, stage):
    state, root, band = site
    first = shadow.build(state, root)
    prior = committed(state)
    for i in range(110):
        shutil.copyfile(SAMPLES[0], band / f"copy-{i:03}.fits")
    code = """
import os, sys
from pathlib import Path
from rt4_online import archive_db as store, archive_shadow as shadow
from rt4_online.archive_delta import Delta

stage, state, root = sys.argv[1:]
apply = Delta.apply
inspect = store.inspect
def interrupt(self, db):
    db.execute("PRAGMA cache_size=8")
    apply(self, db)
    os._exit(73)
def after(path, **kwargs):
    if not kwargs.get("verify"):
        os._exit(73)
    return inspect(path, **kwargs)
if stage == "before":
    shadow.project = lambda *a, **kw: os._exit(73)
elif stage == "during":
    Delta.apply = interrupt
else:
    store.inspect = after
shadow.refresh(Path(state), Path(root))
"""
    child = subprocess.run([sys.executable, "-c", code, stage, state, root], timeout=30)
    assert child.returncode == 73
    if stage == "during":
        suffix = "-wal" if first["journal"] == "wal" else "-journal"
        assert (state / ("db/archive.db" + suffix)).stat().st_size > 0
    restored = store.recover(state, root)
    assert restored["recovered"] == (stage == "during" and first["journal"] == "delete")
    if stage == "committed":
        assert first["generation"] != restored["generation"]
    else:
        assert prior == committed(state)
    result = equivalent(state, root)
    assert result["published"] == (stage != "committed")
    assert result["scan"]["candidate_files"] == 112
