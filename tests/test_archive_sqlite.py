"""Only disposable B4 pairs. No SQLite activation in the serving application."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from shutil import copyfile
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

import pytest

from rt4_online import (archive, archive_db as store, archive_live as live, archive_matching,
                        archive_shadow as shadow, archive_sqlite as sql, create_app, shadow_reads)
from rt4_online.archive_schema import DatabaseError
from test_archive import open_request
from test_archive_collections import OTHER, variant
from test_archive_flags import snapshot
from test_archive_import import Client
from test_archive_live import KEY, config, tree
from test_archive_replacement import app, change
from test_archive_shadow import site
from test_transitions import X, X_CARDS, X_KEY, policy
from test_viewer import SAMPLES, dataset_url, mutation, upload


def pair(tree):
    root, index, band = tree
    live.refresh(root, index)
    store.initialize(index.parent, root)
    shadow.build(index.parent, root)
    return sql.SQLiteIndex(index.parent, root, enable_all=True)


def test_selective_catalogue_and_evidence(tree, policy):
    root, index, band = tree
    rules, save = policy
    rules[X]["sub_cat"] = "m_band"
    save()
    variant(band / "run/b.fits", "CepA", 1)
    variant(band / "other_123456.fits", "CepA", 1, MOLECULE="UNKNOWN")
    variant(band / "x.fits", "cepa", **X_CARDS)
    variant(band / "x2.fits", "cepa", 1, **X_CARDS)
    variant(band / "conflict.fits", "cepa", RESTFREQ=123)
    (band / "bad.fits").write_bytes(b"bad")
    (band / "flagged_obs.dat").write_text("a.fits\na.fits\nx.fits\nghost.fits\n")
    reader = pair(tree)
    app = create_app(config=config(root, index, [OTHER, KEY]))
    archive = app.extensions["archive"]
    view = sql.SQLiteIndex(index.parent, root, [OTHER, KEY]).read()
    assert list(view.catalogue().choices) == [OTHER, KEY]
    assert view.catalogue().filters == archive.read().catalogue().filters
    assert view.search(" g109.871 ") == view.search("CePa", band="m_band") == (OTHER, KEY)
    assert not view.search("gcepa") and not view.search(line=X)
    assert view.select([KEY, OTHER]) == archive.read().select([KEY, OTHER])
    assert reader.read().select([KEY, X_KEY]) is None
    for ids in ([], [KEY, KEY], ["unknown"], [X_KEY], [KEY, X_KEY]):
        assert view.select(ids) is None and not view.history(ids)
    evidence = sql.SQLiteEvidence(view)
    with archive.evidence(archive.version, app.extensions["resources"]) as original:
        assert evidence.flag_digests == original.flag_digests
        assert list(original.files()) == list(evidence.files())
    choices = archive.read().catalogue().choices
    expected = archive_matching.Catalogue(archive, app.extensions["resources"], replacements=True).inventory()
    actual = archive_matching.Inventory(archive, choices, archive.version, evidence, replacements=True)
    for name in ("matches", "targets", "occurrences", "withheld", "ambiguous", "locations"):
        assert getattr(actual, name) == getattr(expected, name)
    bad = str((band / "bad.fits").relative_to(root))
    assert evidence.review("review", bad)[0][0] == "rejected"
    item, = evidence.find("destination", str((band / "a.fits").relative_to(root)))
    for kind, value in archive_matching.evidence(item.row):
        if value is not None:
            assert item in evidence.find(kind, value)
    report = shadow_reads.compare(index.parent, root)
    assert report["status"] == "equivalent" and report["restricted"]["denial"] == 12
    assert str(root) not in json.dumps(report)


def test_batch_and_selection_cost(tree, monkeypatch):
    root, index, band = tree
    for i in range(40):
        variant(band / f"{i}.fits", f"alias{i}")
    reader = pair(tree)
    view = reader.read()
    calls = []
    query = sql.SQLiteSnapshot.query

    def counted(self, statement, params=()):
        rows = query(self, statement, params)
        calls.append(len(rows))
        return rows

    def fail(*args, **kwargs):
        pytest.fail("Unexpected traversal, decode or ZIP read")

    monkeypatch.setattr(sql.SQLiteSnapshot, "query", counted)
    monkeypatch.setattr(live, "walk", fail)
    monkeypatch.setattr(archive.ArchiveFile, "_open", fail)
    monkeypatch.setattr(ZipFile, "read", fail)
    assert view.select([KEY]).count == 2 and calls == [1, 2]
    calls.clear()
    # Catalogue SQL has its own traced boundary in test_archive_summaries.
    assert len(view.catalogue().choices) == 41 and not calls
    assert not hasattr(view.catalogue().choices[KEY], "members")
    assert not calls
    with view.connection() as db:
        plan = list(db.execute("EXPLAIN QUERY PLAN " + sql.MEMBERS, (json.dumps([KEY]),)))
        assert any("SEARCH m " in row[3] and "dataset_id=?" in row[3] for row in plan)
        assert not any("SCAN f" in row[3] for row in plan)


def test_stale_pair_and_session(tree):
    root, index, band = tree
    reader = pair(tree)
    app = create_app(config={"TESTING": True})
    app.extensions["archive_index"] = reader
    client = app.test_client()
    client.get("/archive")
    first = reader.read()
    assert open_request(client, KEY).status_code == 200
    url = dataset_url(client)
    initial = client.get(url).json
    assert len(initial["observations"]) == 1
    (band / "flagged_obs.dat").write_text("b.fits\n")
    live.refresh(root, index)
    assert shadow_reads.compare(index.parent, root)["status"] == "incomparable"
    shadow.build(index.parent, root)
    assert client.get(url).json == initial
    assert client.get("/archive", headers={"X-Archive-Catalogue": first.generation.stamp}).status_code == 409
    assert mutation(client, url + "/archive-flags").status_code == 200
    assert len(client.get(dataset_url(client)).json["observations"]) == 2
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"
    with pytest.raises(DatabaseError, match="DB_STALE"):
        first.catalogue()


def test_generation_change_between_queries(tree, monkeypatch):
    root, index, band = tree
    reader = pair(tree)
    view = reader.read()
    original = sql.SQLiteSnapshot.headers

    def publish(self, ids):
        headers = original(self, ids)
        copyfile(SAMPLES[2], band / "new.fits")
        shadow.build(index.parent, root)
        return headers

    with monkeypatch.context() as patch:
        patch.setattr(sql.SQLiteSnapshot, "headers", publish)
        with pytest.raises(DatabaseError, match="DB_STALE"):
            view.select([KEY])
    assert reader.read().select([KEY]).count == 3


def test_concurrent_publication(tree, monkeypatch):
    root, index, band = tree
    reader = pair(tree)
    old = reader.read()
    assert old.catalogue().choices[KEY].count == 2
    copyfile(SAMPLES[2], band / "late.fits")
    install = shadow.install

    def during(db, candidate):
        install(db, candidate)
        with ThreadPoolExecutor(max_workers=1) as pool:
            prior = pool.submit(reader.read).result(timeout=5)
            assert prior.generation == old.generation
            assert pool.submit(prior.catalogue).result(timeout=5).choices[KEY].count == 2
            assert pool.submit(prior.select, [KEY]).result(timeout=5).count == 2

    monkeypatch.setattr(shadow, "install", during)
    shadow.build(index.parent, root)
    assert reader.read().catalogue().choices[KEY].count == 3


@pytest.mark.parametrize("problem", ["missing", "corrupt", "schema", "replacement", "busy"])
def test_failed_read_isolated_from_zip(tree, problem, monkeypatch, tmp_path):
    root, index, band = tree
    reader = pair(tree)
    path = reader.path
    old = reader.read()
    with store.connection(path, writable=True):
        pass
    backup = tmp_path / "saved"
    backup.write_bytes(path.read_bytes())
    backup.chmod(0o600)
    monkeypatch.setattr(store, "TIMEOUT", 0.02)
    with closing(sqlite3.connect(path)) as db:
        if problem == "missing":
            path.unlink()
        if problem == "corrupt":
            path.write_bytes(b"not sqlite")
        if problem == "replacement":
            copyfile(backup, tmp_path / "copy").chmod(0o600)
            (tmp_path / "copy").replace(path)
        if problem == "schema":
            db.execute("PRAGMA user_version=999")
        if problem == "busy":
            # An exclusive rollback-mode writer blocks readers on either runtime.
            assert db.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
            db.execute("BEGIN EXCLUSIVE")
        codes = dict(missing="DB_MISSING", corrupt="DB_CORRUPT", schema="DB_UNSUPPORTED_VERSION",
                     replacement="DB_CHANGED", busy="DB_BUSY")
        with pytest.raises(DatabaseError, match=codes[problem]):
            old.select([KEY])
        if problem != "replacement":
            with pytest.raises(DatabaseError, match=codes[problem]):
                shadow_reads.compare(index.parent, root)
        client = create_app(config=config(root, index)).test_client()
        assert client.get("/archive").status_code == 200
        assert open_request(client, KEY).status_code == 200
    backup.replace(path)
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"


def test_disabled_and_pinned(tree, tmp_path, monkeypatch):
    root, index, band = tree
    monkeypatch.setattr(store, "connection", lambda *a, **k: pytest.fail("Unexpected SQLite"))
    client = create_app(config=config(root, index)).test_client()
    client.get("/")
    assert open_request(client, KEY).status_code == 200
    pinned, key, _ = snapshot(tmp_path / "other")
    client = create_app(config=pinned).test_client()
    client.get("/")
    assert open_request(client, key).status_code == 200
    assert upload(client, SAMPLES[0]).status_code == 303
    assert client.get(dataset_url(client) + "/archive-flags").status_code == 404


def test_history_and_matching(tree, app, tmp_path):
    root, index, band = tree
    reader = pair(tree)
    original = reader.read().history([KEY])
    user = Client(app)
    item = user.add(change(tmp_path, sample=True), "a.fits")
    assert user.review()[0]["flagged"]
    assert user.confirm(item, confirm="replace").status_code == 200
    shadow.build(index.parent, root)
    versions = reader.read().history([KEY])
    assert len(versions) == 3
    old, = [row for row in versions if row[7]]
    new, = [row for row in versions if row[4]]
    assert old[2] == new[4] and old[1] == new[1]
    assert old[2] in {row[2] for row in original}
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"


def test_cli_empty_and_all_flagged(site):
    state, root, band = site
    (band / "flagged_obs.dat").write_text("0.fits\n1.fits\n")
    live.refresh(root, state / "index.zip")
    shadow.build(state, root)

    def cli(*args):
        return subprocess.run([sys.executable, "-m", "rt4_online", "index", "compare-reads", *args],
                              capture_output=True, text=True, timeout=30)

    result = cli()
    assert result.returncode == 0 and json.loads(result.stdout)["checks"]["refusal"] == 1
    empty = cli("--enable", "rt4-v1-" + "0" * 64)
    assert empty.returncode == 0 and json.loads(empty.stdout)["datasets"] == 0
    (band / "flagged_obs.dat").unlink()
    result = cli()
    assert result.returncode == 1 and json.loads(result.stdout)["status"] == "incomparable"
    assert str(root) not in result.stdout


def test_publication_during_comparison_is_incomparable(tree, monkeypatch):
    root, index, band = tree
    pair(tree)
    validate = shadow_reads.validate

    def replace(*args):
        report = validate(*args)
        assert report["status"] == "equivalent"
        path = index.with_suffix(".next")
        copyfile(index, path)
        path.chmod(0o600)
        path.replace(index)
        return report

    with monkeypatch.context() as patch:
        patch.setattr(shadow_reads, "validate", replace)
        assert shadow_reads.compare(index.parent, root) == dict(status="incomparable", error="DB_STALE")
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"


def test_failed_comparison_does_not_fall_back(tree, monkeypatch):
    root, index, band = tree
    pair(tree)
    app = create_app(config=config(root, index))
    client = app.test_client()
    with monkeypatch.context() as patch:
        patch.setattr(sql.SQLiteSnapshot, "search", lambda *args, **kwargs: ())
        with pytest.raises(DatabaseError, match="DB_READ_SEARCH"):
            shadow_reads.compare(index.parent, root)
        assert client.get("/archive").status_code == 200
        assert open_request(client, KEY).status_code == 200
    assert shadow_reads.compare(index.parent, root)["status"] == "equivalent"


def test_withheld_and_pending_are_never_published(tree):
    root, index, band = tree
    (band / "flagged_obs.dat").write_bytes(b"\xff")
    reader = pair(tree)
    view = reader.read()
    assert not view.catalogue().choices and view.select([KEY]) is None
    private = sql.SQLiteEvidence(view)
    assert private.review("review", str((band / "a.fits").relative_to(root)))[0][0] == "withheld"
    assert shadow_reads.compare(index.parent, root)["datasets"] == 0
    pending = index.with_name("index.zip.flags-pending")
    pending.write_bytes(b"pending evidence")
    with pytest.raises(archive.ArchiveConfigError, match="Pending archive transaction"):
        shadow_reads.compare(index.parent, root)
    assert pending.read_bytes() == b"pending evidence"
