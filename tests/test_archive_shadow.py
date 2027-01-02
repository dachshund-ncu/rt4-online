"""Full shadow scans only in disposable roots, including native process crash recovery."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

import pytest

from rt4_online import archive_db as store, archive_live as live, archive_shadow as shadow, create_app
from rt4_online.archive_schema import DatabaseError
from rt4_online.shadow_compare import compare
from rt4_online.transitions import registry_path
from test_archive_import import Client
from test_archive_live import tree
from test_archive_replacement import app, change
from test_maintenance import backend, good, local
from test_molecule import execute, local as normalization_site
from test_viewer import amended, SAMPLES


@pytest.fixture
def site(tmp_path, monkeypatch):
    state = tmp_path / "state"
    root = tmp_path / "fits"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    for i, sample in enumerate(SAMPLES[:2]):
        shutil.copyfile(sample, band / f"{i}.fits")
    rules = tmp_path / "rules.yaml"
    shutil.copyfile(registry_path(), rules)
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(rules))
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(root))
    monkeypatch.setenv("RT4_ARCHIVE_STATE", str(state))
    store.initialize(state, root)
    return state, root, band


def rows(state, sql):
    with store.connection(state / "db/archive.db") as db:
        return db.execute(sql).fetchall()


def reference(state, root):
    live.refresh(root, state / "index.zip")
    result = compare(state, root)
    assert not result["mismatches"], result
    return result


def identities(state):
    return rows(state, """SELECT path,obs_id,product_id,version_key,f.sha256 FROM physical_file f
                        JOIN product USING(product_id) ORDER BY path""")


def test_build_rebuild_and_relocate(site, tmp_path):
    state, root, band = site
    path = state / "db/archive.db"
    others = [path.with_name(name) for name in ("users.db", "audit.db")]
    for item in others:
        item.write_bytes(os.urandom(35))
    before = [(item.read_bytes(), item.stat().st_ctime_ns) for item in others]
    shutil.copyfile(band / "0.fits", band / "same.fits")
    (band / "junk.fits").write_bytes(b"not fits")
    first = shadow.build(state, root)
    assert first["files"] == {"accepted": 3, "rejected": 1}
    assert not (state / "index.zip").exists()
    assert rows(state, "SELECT count(*) FROM approved_product") == [(0,)]
    assert rows(state, "SELECT count(*) FROM reduction") == [(0,)]
    assert rows(state, "SELECT count(*) FROM finding WHERE reason='identical_bytes'") == [(1,)]
    ids = identities(state)
    assert len({obs for _, obs, *_ in ids}) == 3
    unchanged = path.read_bytes(), path.stat().st_mtime_ns
    repeat = shadow.build(state, root)
    assert not repeat["published"] and first["generation"] == repeat["generation"]
    assert unchanged == (path.read_bytes(), path.stat().st_mtime_ns)
    # Close a final writer so SQLite itself retires WAL sidecars before isolated removal.
    with store.connection(path, writable=True):
        pass
    assert not store.files(path)[1]
    path.unlink()
    store.initialize(state, root)
    assert shadow.build(state, root)["digest"] == first["digest"]
    assert identities(state) == ids
    assert reference(state, root)["samples"]["S1"]["members"] == 3
    relocated = tmp_path / "copy"
    other = tmp_path / "other"
    shutil.copytree(root, relocated)
    store.initialize(other, relocated)
    shadow.build(other, relocated)
    assert identities(other) == ids
    reference(other, relocated)
    assert [(item.read_bytes(), item.stat().st_ctime_ns) for item in others] == before


def test_changes_and_masks(site):
    state, root, band = site
    flag = band / "flagged_obs.dat"
    amended(band, "other.fits", OBJECT="alias")
    flag.write_bytes(b"dir/0.fits\r\n0.fits\nabsent.fits\nOther.fits\n")
    first = shadow.build(state, root)
    assert first["rows"]["flag_record"] == 4 and first["rows"]["dataset_flag"] == 2
    assert reference(state, root)["selection"] == {"included": 2, "excluded": 1}
    old = identities(state)
    flag.write_bytes(b"1.fits\nother.fits\n")
    second = shadow.build(state, root)
    assert second["base"] == first["generation"] and second["published"]
    assert identities(state) == old and reference(state, root)["selection"]["excluded"] == 2
    shutil.copyfile(SAMPLES[2], band / "0.fits")
    third = shadow.build(state, root)
    assert third["published"] and identities(state)[0][1] != old[0][1]
    reference(state, root)
    rules = registry_path()
    rules.write_text(rules.read_text().replace("6652518000", "6652518001"))
    changed = shadow.build(state, root)
    assert changed["published"] and changed["registry_digest"] != third["registry_digest"]
    reference(state, root)
    flag.write_bytes(b"\xff")
    bad = shadow.build(state, root)
    assert bad["files"] == {"withheld": 3}
    assert bad["rows"]["physical_file"] == 3 and not bad["rows"]["membership"]
    reference(state, root)
    flag.unlink()
    assert shadow.build(state, root)["files"]["accepted"] == 3
    reference(state, root)


def test_history(tree, app, tmp_path):
    root, index, band = tree
    state = index.parent
    store.initialize(state, root)
    shadow.build(state, root)
    old = identities(state)
    user = Client(app)
    item = user.add(change(tmp_path, sample=True), "a.fits")
    assert user.review()[0]["flagged"]
    assert user.confirm(item, confirm="replace").status_code == 200
    assert shadow.build(state, root)["published"]
    current = identities(state)
    assert current[0][1] == old[0][1] and current[0][2] != old[0][2]
    assert rows(state, "SELECT supersedes FROM product WHERE supersedes IS NOT NULL") == [(old[0][2],)]
    assert rows(state, "SELECT count(*) FROM catalogue_member WHERE excluded") == [(2,)]
    assert not compare(state, root)["mismatches"]
    copy = tmp_path / "relocated"
    second = tmp_path / "isolated"
    shutil.copytree(root, copy)
    store.initialize(second, copy)
    shutil.copytree(state / "index.zip.versions", second / "index.zip.versions")
    shadow.build(second, copy, root)
    assert identities(second) == current
    backup = next((second / "index.zip.versions").glob("*/*.fits"))
    backup.write_bytes(b"corrupt")
    shadow.build(second, copy, root)
    assert identities(second)[0][1] != old[0][1]
    assert rows(second, "SELECT count(*) FROM finding WHERE reason='unverified_history'") == [(1,)]


@pytest.mark.parametrize("stage", ["flag", "file", "yaml", "late", "generation", "failed"])
def test_stale_and_rollback(site, stage, monkeypatch):
    state, root, band = site
    path = state / "db/archive.db"
    prior = shadow.build(state, root)
    original = shadow.project
    install = shadow.install
    flag = band / "flagged_obs.dat"
    flag.write_text("0.fits\n")

    def change_during_scan(*args):
        original(*args)
        if stage == "flag":
            flag.write_text("1.fits\n")
        if stage == "file":
            shutil.copyfile(SAMPLES[3], band / "extra.fits")
        if stage == "yaml":
            registry_path().write_text(registry_path().read_text() + "\n# late edit")
        if stage == "generation":
            with store.connection(path, writable=True) as db:
                db.execute("UPDATE generation SET token='newer'")

    def change_during_write(db, candidate):
        install(db, candidate)
        if stage == "late":
            flag.write_text("1.fits\n")
        if stage == "failed":
            db.execute("UPDATE physical_file SET fits_object='broken'")

    monkeypatch.setattr(shadow, "project", change_during_scan)
    monkeypatch.setattr(shadow, "install", change_during_write)
    with pytest.raises(DatabaseError, match="DB_STALE|DB_SHADOW"):
        shadow.build(state, root)
    assert store.inspect(path, verify=True)["generation"] == ("newer" if stage == "generation" else prior["generation"])
    assert rows(state, "SELECT count(*) FROM flag_record") == [(0,)]


def test_lease_and_pending(site):
    state, root, band = site
    index = state / "index.zip"
    start = monotonic()
    with live.refresh_lock(index), pytest.raises(DatabaseError, match="DB_BUSY"):
        shadow.build(state, root)
    assert monotonic() - start < 1
    pending = state / "index.zip.flags-pending"
    pending.write_bytes(b"evidence")
    with pytest.raises(ValueError, match="Pending archive transaction"):
        shadow.build(state, root)
    assert pending.read_bytes() == b"evidence"


@pytest.mark.parametrize("damage,category", [
    ("UPDATE physical_file SET spectral_sha256='wrong'", "physical_file"),
    ("UPDATE membership SET mjd_utc=mjd_utc+1", "membership"),
    ("DELETE FROM alias", "alias"),
    ("DELETE FROM flag_record", "exclusions"),
    ("DELETE FROM finding", "finding"),
    ("UPDATE observation SET time_original='lost'", "observation"),
])
def test_comparison_reopens_and_detects_changes(site, damage, category):
    state, root, band = site
    (band / "flagged_obs.dat").write_text("0.fits\nunmatched\n")
    shadow.build(state, root)
    reference(state, root)
    with store.connection(state / "db/archive.db", writable=True) as db:
        db.execute(damage)
    result = compare(state, root)
    assert result["status"] == "mismatch" and result["mismatches"][category]
    assert result["examples"][category]


def test_populated_restic_restore(backend):
    state, root = backend.state, backend.root
    store.initialize(state, root)
    report = shadow.build(state, root)
    assert report["rows"]["membership"] == 1
    assert good(backend.cfg, "backup")["archive_database"]["generation"] == report["generation"]
    restored = good(backend.cfg, "restore-test")["archive_database"]
    assert restored["integrity"] == "ok" and restored["generation"] == report["generation"]


def test_cli(site):
    state, root, band = site

    def cli(action, code=0):
        proc = subprocess.run([sys.executable, "-m", "rt4_online", "index", action],
                              text=True, capture_output=True, timeout=20)
        assert proc.returncode == code and str(root) not in proc.stdout, proc
        return json.loads(proc.stdout)

    assert cli("build")["published"]
    assert cli("compare", 1)["error"] == "DB_ZIP_MISSING"
    live.refresh(root, state / "index.zip")
    assert cli("compare")["status"] == "equivalent"
    assert not cli("build")["published"]


@pytest.mark.parametrize("stage", ["scan", "transaction"])
def test_crash_reopen_restore_and_zip(site, stage, tmp_path):
    state, root, band = site
    path = state / "db/archive.db"
    for i in range(110):
        shutil.copyfile(SAMPLES[0], band / f"copy-{i:03}.fits")
    first = shadow.build(state, root)
    reference(state, root)
    policy = registry_path().read_bytes()
    registry_path().write_bytes(policy.replace(b"6652518000", b"6652518001"))
    before = path.read_bytes()
    code = """
import os, sys
from pathlib import Path
from rt4_online import archive_shadow as shadow
original = shadow.install
def interrupt(db, candidate):
    db.execute("PRAGMA cache_size=8")
    original(db, candidate)
    os._exit(73)
if sys.argv[1] == "scan":
    shadow.project = lambda *args: os._exit(73)
else:
    shadow.install = interrupt
shadow.build(Path(sys.argv[2]), Path(sys.argv[3]))
"""
    child = subprocess.run([sys.executable, "-c", code, stage, state, root], timeout=30)
    assert child.returncode == 73
    registry_path().write_bytes(policy)
    if stage == "transaction":
        if first["journal"] == "delete":
            assert path.read_bytes() != before
            assert path.with_suffix(".db-journal").stat().st_size > 100_000
            with pytest.raises(DatabaseError, match="DB_RECOVERY_REQUIRED"):
                store.inspect(path)
        else:
            assert path.with_suffix(".db-wal").stat().st_size > 100_000
    app = create_app(config={"ARCHIVE_ROOT": root, "ARCHIVE_INDEX": state / "index.zip",
                             "ARCHIVE_ENABLE_ALL": True})
    assert app.test_client().get("/archive").status_code == 200
    report = store.recover(state, root)
    assert report["recovered"] == (stage == "transaction" and first["journal"] == "delete")
    assert report["generation"] == first["generation"]
    assert compare(state, root)["status"] == "equivalent"
    folder = tmp_path / "isolated"
    backup = store.backup(path, folder)
    assert store.verify_image(folder / path.name, store.image_identity(backup))["integrity"] == "ok"
    assert compare(state, root, image=folder / path.name)["status"] == "equivalent"


def test_publication_is_atomic_for_readers(site, monkeypatch):
    state, root, band = site
    first = shadow.build(state, root)
    (band / "flagged_obs.dat").write_text("1.fits\n")
    install = shadow.install

    def observe(db, candidate):
        install(db, candidate)
        assert not db.execute("SELECT * FROM generation").fetchall()
        assert rows(state, "SELECT token FROM generation") == [(first["generation"],)]
        assert rows(state, "SELECT sum(excluded) FROM member") == [(0,)]

    monkeypatch.setattr(shadow, "install", observe)
    assert shadow.build(state, root)["base"] == first["generation"]
    assert rows(state, "SELECT sum(excluded) FROM member") == [(1,)]


def test_foreign_unmanaged_data_prevents_publication(site):
    state, root, band = site
    shadow.build(state, root)
    with store.connection(state / "db/archive.db", writable=True) as db:
        db.execute("INSERT INTO approved_product SELECT obs_id, 'internal', product_id, 'fixture' FROM product")
    with pytest.raises(DatabaseError, match="DB_UNMANAGED_DATA"):
        shadow.build(state, root)
    assert rows(state, "SELECT count(*) FROM approved_product") == [(2,)]


def test_normalization_and_restore_chain(normalization_site):
    from rt4_online import pilot

    state, band = normalization_site
    root = band.parents[1]
    amended(band, "sample.fits", MOLECULE="ch3oh 6668")
    (band / "flagged_obs.dat").write_text("sample.fits\n")
    pilot.run("molecule-report")
    store.initialize(state, root)
    shadow.build(state, root)
    original, = identities(state)
    execute(state)
    tx, = (state / "index.zip.versions").iterdir()
    shadow.build(state, root)
    corrected, = identities(state)
    assert original[1] == corrected[1] and original[2] != corrected[2]
    execute(state, restore=tx.name)
    shadow.build(state, root)
    current, = identities(state)
    assert current[1] == original[1] and current[-1] == original[-1] and current[2] != original[2]
    assert rows(state, "SELECT count(*) FROM catalogue_member WHERE excluded") == [(3,)]
    assert compare(state, root)["status"] == "equivalent"


def test_rejected_transition_and_ambiguous_locations(site):
    state, root, band = site
    other = root / "107.29+5.64/m_band"
    other.mkdir(parents=True)
    shutil.copyfile(SAMPLES[0], other / "copy.fits")
    amended(band, "bad.fits", FREQ=10)
    result = shadow.build(state, root)
    assert result["files"]["rejected"] == 4
    assert rows(state, "SELECT count(*) FROM physical_file WHERE spectral_sha256 IS NOT NULL") == [(4,)]
    assert rows(state, "SELECT count(*) FROM finding WHERE reason='multiple_locations'") == [(1,)]
    reference(state, root)


def test_missing_shadow_does_not_change_live_zip(site):
    state, root, band = site
    index = state / "index.zip"
    live.refresh(root, index)
    before = index.read_bytes()
    path = state / "db/archive.db"
    with store.connection(path, writable=True):
        pass
    assert not store.files(path)[1]
    path.unlink()
    with pytest.raises(DatabaseError, match="DB_MISSING"):
        shadow.build(state, root)
    path.write_bytes(b"corrupt")
    path.chmod(0o600)
    with pytest.raises(DatabaseError, match="DB_CORRUPT"):
        shadow.build(state, root)
    assert index.read_bytes() == before and live.LiveArchive(root, index, None, enable_all=True).read().catalogue().choices


def test_stale_zip_flags_explained(site):
    state, root, band = site
    live.refresh(root, state / "index.zip")
    (band / "flagged_obs.dat").write_text("1.fits\n")
    shadow.build(state, root)
    assert compare(state, root)["mismatches"] == {"flag_digests": 1}
    reference(state, root)
