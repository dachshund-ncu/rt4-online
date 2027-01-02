"""B2. All databases, deliberate failures and restores are confined to private fixtures."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
from time import monotonic

import pytest

from rt4_online import archive_db as store, archive_schema as schema, create_app, pilot
from rt4_online import maintenance_backup as storage
from rt4_online.archive_schema import DatabaseError
from test_maintenance import backend, good, local


@pytest.fixture
def site(tmp_path):
    root, state = tmp_path / "fits", tmp_path / "private state #1"
    root.mkdir()
    return state, root


@pytest.fixture
def database(site):
    assert store.initialize(*site)["created"]
    return store.location(*site)


def publish(db):
    db.execute("INSERT INTO registry VALUES (?, '{}')", ("a" * 64,))
    db.execute("""INSERT INTO generation VALUES
        (1,'g1',NULL,NULL,'2027-01-01T00:00:00Z','test','root',?,'rest','full','1','{}','{}')""",
               ("a" * 64,))
    db.execute("INSERT INTO observatory VALUES ('rt4', 'test')")


def test_pilot_resolution_and_cli(tmp_path, monkeypatch, pilot_umask):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / "fits"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("RT4_ARCHIVE_")}
    env.update(HOME=str(tmp_path), RT4_ARCHIVE_ROOT=str(root))

    def command(name, code=0):
        result = subprocess.run([sys.executable, "-m", "rt4_online", "index", name], env=env,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == code, result
        assert str(tmp_path) not in result.stdout
        return json.loads(result.stdout)

    default = tmp_path / ".local/state/rt4-pilot"
    assert command("status")["status"] == "missing" and not default.exists()
    assert command("verify", 1)["status"] == "missing" and not default.exists()
    assert command("init")["status"] == "empty"
    assert (default / "db/archive.db").is_file()
    (tmp_path / "archive.conf").write_text(f"RT4_ARCHIVE_STATE={tmp_path}/file\n")
    assert command("status")["status"] == "missing"
    env["RT4_ARCHIVE_STATE"] = str(tmp_path / "override")
    assert command("init")["created"] and not (tmp_path / "file").exists()
    assert command("verify")["integrity"] == "ok"
    assert command("backup-test")["standalone"]
    (tmp_path / "override/db/archive.db").write_bytes(b"not sqlite")
    assert command("init", 1)["error"] == "DB_CORRUPT"


def test_empty_identity_permissions_and_repeated_init(site, database):
    info = store.initialize(*site)
    assert not info["created"] and info["generation"] is None and info["status"] == "empty"
    assert info["sqlite"] == sqlite3.sqlite_version and info["source_id"]
    assert info["schema_version"] == 1 and info["busy_timeout_ms"] == 2000
    assert (info["journal"], info["synchronous"]) == (("wal", "FULL") if info["wal_supported"]
                                                       else ("delete", "EXTRA"))
    assert stat.S_IMODE(database.parent.stat().st_mode) == 0o700
    with store.connection(database, writable=True) as db:
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.execute("PRAGMA application_id").fetchone() == (schema.APPLICATION_ID,)
        assert db.execute("PRAGMA temp_store").fetchone() == (2,)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO telescope VALUES ('id', 'missing', 'name')")
        publish(db)
        for file in database.parent.iterdir():
            assert file.name.startswith("archive.db")
            assert stat.S_IMODE(file.stat().st_mode) == 0o600 and file.stat().st_uid == os.geteuid()
        names = {row[1] for row in schema.objects(db)}
        assert {"member", "catalogue_member", "verified_reduction", "flag_match", "product_identity"} <= names
        assert not {"account", "role", "policy"} & names
    assert store.initialize(*site)["generation"] == "g1"
    with store.connection(database) as db:
        assert db.execute("PRAGMA query_only").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM registry")


@pytest.mark.parametrize("sql,code", [
    ("PRAGMA user_version=999", "DB_UNSUPPORTED_VERSION"),
    ("PRAGMA application_id=42", "DB_IDENTITY"),
    ("DROP VIEW member", "DB_SCHEMA"),
    ("DROP INDEX flag_match", "DB_SCHEMA"),
    ("DROP TRIGGER product_identity", "DB_SCHEMA"),
    ("DROP TABLE finding", "DB_SCHEMA"),
    ("INSERT INTO registry VALUES (printf('%064d',0),'{}')", "DB_NO_GENERATION"),
    ("INSERT INTO telescope VALUES ('id','missing','name')", "DB_FOREIGN_KEYS"),
])
def test_refuse_incompatible(site, database, sql, code):
    with closing(sqlite3.connect(database, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute(sql)
    original = database.read_bytes()
    with pytest.raises(DatabaseError, match=code):
        store.initialize(*site)
    assert database.read_bytes() == original


def test_unrelated_same_version(site):
    path = store.location(*site, create=True)
    store.create_empty(path)
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER)")
        db.execute("PRAGMA user_version=1")
    original = path.read_bytes()
    with pytest.raises(DatabaseError, match="DB_IDENTITY"):
        store.initialize(*site)
    assert path.read_bytes() == original


@pytest.mark.parametrize("damage", ["empty", "junk", "truncate", "page"])
def test_damage(site, database, damage):
    raw = bytearray(database.read_bytes())
    raw[4096] = 0xff
    data = {"empty": b"", "junk": b"junk", "truncate": raw[:220], "page": raw}[damage]
    database.write_bytes(data)
    with pytest.raises(DatabaseError, match="DB_INTERRUPTED|DB_CORRUPT"):
        store.initialize(*site)
    assert database.read_bytes() == data


@pytest.mark.parametrize("problem", ["state", "directory", "file", "owner", "symlink", "sidecar", "fifo", "hardlink"])
def test_private_storage(site, database, tmp_path, problem, monkeypatch):
    state, root = site
    if problem == "owner":
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    elif problem == "symlink":
        real = database.rename(tmp_path / "outside")
        database.symlink_to(real)
    elif problem == "sidecar":
        sidecar = database.with_name("archive.db-journal")
        sidecar.symlink_to(tmp_path / "outside")
    elif problem == "hardlink":
        os.link(database, tmp_path / "outside")
    elif problem == "fifo":
        database.unlink()
        os.mkfifo(database, 0o600)
    else:
        {"state": state, "directory": database.parent, "file": database}[problem].chmod(0o755)
    with pytest.raises(DatabaseError, match="DB_(UNSAFE|OWNER|PERMISSIONS)"):
        store.initialize(*site)


def test_location_guards(site, tmp_path):
    state, root = site
    for target in (root, root / "inside", Path("relative"), Path(__file__).resolve().parents[1] / "state"):
        with pytest.raises(DatabaseError):
            store.location(target, root)
    real = tmp_path / "other"
    real.mkdir(mode=0o700)
    state.symlink_to(real)
    with pytest.raises(DatabaseError):
        store.initialize(*site)
    assert not list(real.iterdir())


def test_initialization_interrupted_then_retried(site):
    state, root = site
    code = """
import os, sys
from pathlib import Path
from rt4_online import archive_db as store
def crash(*args):
    os._exit(73)
store.schema.integrity = crash
store.initialize(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    child = subprocess.run([sys.executable, "-c", code, state, root], timeout=15)
    assert child.returncode == 73 and not store.location(*site).exists()
    with pytest.raises(DatabaseError, match="DB_INTERRUPTED"):
        store.operate("status", *site)
    assert store.initialize(*site)["created"]


def test_concurrent_initialization(site):
    def attempt(_):
        try:
            return store.initialize(*site)["created"]
        except DatabaseError as exc:
            assert str(exc) == "DB_BUSY"
            return False

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(attempt, range(4))) == 1
    assert store.inspect(store.location(*site), verify=True)["status"] == "empty"


def test_migration_rollback_and_retry(database):
    with store.connection(database, writable=True) as db:
        publish(db)
    ddl = "CREATE TABLE disposable (id INTEGER PRIMARY KEY)"
    with store._open(database, writable=True) as db:
        with pytest.raises(sqlite3.OperationalError):
            schema.migrate(db, 1, 2, [ddl, ddl], ())
        schema.identity(db)
        with pytest.raises(DatabaseError, match="DB_SCHEMA"):
            schema.migrate(db, 1, 2, [ddl], ())
        schema.identity(db)
        assert schema.generation(db)["generation"] == "g1"
        target = tuple(sorted((*schema.expected(), ("table", "disposable", "disposable", ddl))))
        schema.migrate(db, 1, 2, [ddl], target)
        schema.identity(db, 2, target)
        assert schema.generation(db)["generation"] == "g1"


def test_bounded_lock_and_cleanup(database, monkeypatch):
    monkeypatch.setattr(store, "TIMEOUT", 0.1)
    with store.connection(database, writable=True) as writer:
        start = monotonic()
        with pytest.raises(DatabaseError, match="DB_BUSY"):
            with store.connection(database, writable=True):
                pytest.fail("Two writers")
        assert 0.07 <= monotonic() - start < 1
    for writable in (True, False):
        with pytest.raises(KeyboardInterrupt):
            with store.connection(database, writable=writable) as db:
                if writable:
                    publish(db)
                raise KeyboardInterrupt
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            db.execute("SELECT 1")
    assert store.inspect(database, verify=True)["generation"] is None


@pytest.mark.parametrize("number,code", [(errno.ENOSPC, "DB_NO_SPACE"), (errno.EROFS, "DB_READ_ONLY"),
                                         (errno.EACCES, "DB_PERMISSION")])
def test_failed_initialization(site, monkeypatch, number, code):
    def fail(*args):
        raise OSError(number, "private")

    with monkeypatch.context() as patch:
        patch.setattr(store, "create_empty", fail)
        with pytest.raises(DatabaseError, match=code):
            store.initialize(*site)
    assert not list(store.location(*site).parent.iterdir())
    assert store.initialize(*site)["created"]


def test_runtime_gate(site, monkeypatch):
    assert store.wal_fixed((3, 51, 3)) and store.wal_fixed((3, 50, 7)) and store.wal_fixed((3, 44, 6))
    assert not store.wal_fixed((3, 51, 2))
    monkeypatch.setattr(store, "wal_fixed", lambda _: False)
    assert store.initialize(*site)["journal"] == "delete"


def test_active_wal(database, tmp_path, monkeypatch):
    if not store.runtime()["wal_supported"]:
        pytest.skip("Linked SQLite lacks a verified WAL-reset fix")
    with store.connection(database) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        with store.connection(database, writable=True) as writer:
            publish(writer)
        assert schema.generation(reader)["generation"] is None
        assert store.inspect(database)["wal_bytes"] > 0
        with store.connection(database, writable=True) as writer:
            writer.execute("UPDATE generation SET token='uncommitted'")
            backup = store.backup(database, tmp_path / "snapshot")
        assert backup["generation"] == "g1"
        assert store.inspect(database)["generation"] == "uncommitted"
    monkeypatch.setattr(store, "wal_fixed", lambda _: False)
    with pytest.raises(DatabaseError, match="DB_WAL_UNSUPPORTED"):
        store.inspect(database)


def test_standalone_backup_and_neighbours(database, tmp_path, site):
    neighbours = [database.with_name(name) for name in ("users.db", "audit.db")]
    for item in neighbours:
        item.write_bytes(os.urandom(64))
    before = [(item.read_bytes(), item.stat().st_mtime_ns) for item in neighbours]
    with store.connection(database, writable=True) as db:
        publish(db)
    directory = tmp_path / "backup"
    with store.connection(database, writable=True) as db:
        db.execute("UPDATE observatory SET name='uncommitted'")
        result = store.backup(database, directory)
    image, = directory.iterdir()
    assert image.name == "archive.db"
    restored = tmp_path / "isolated"
    shutil.copytree(directory, restored)
    database.unlink()
    assert store.initialize(*site)["generation"] is None
    target = restored / image.name
    assert store.verify_image(target, store.image_identity(result))["generation"] == "g1"
    with store.connection(target) as db:
        assert db.execute("SELECT * FROM observatory").fetchall() == [("rt4", "test")]
    assert before == [(item.read_bytes(), item.stat().st_mtime_ns) for item in neighbours]


def test_failed_staging(database, tmp_path, monkeypatch):
    def fail(*args):
        raise DatabaseError("DB_CORRUPT")

    directory = tmp_path / "backup"
    monkeypatch.setattr(store, "verify_image", fail)
    with pytest.raises(DatabaseError, match="DB_CORRUPT"):
        store.backup(database, directory)
    assert not directory.exists()


def test_zip_only_and_legacy_capture(local):
    app = create_app(config={"ARCHIVE_ROOT": local.root, "ARCHIVE_INDEX": local.index,
                             "ARCHIVE_ENABLE_ALL": True})
    assert app.test_client().get("/archive").status_code == 200
    assert "archive_database" not in storage.capture(local.cfg, local.work)
    assert not (local.state / "db").exists()


def test_encrypted_restore_with_and_without_db(backend):
    b = backend
    previous = good(b.cfg, "backup")
    store.initialize(b.state, b.root)
    path = store.location(b.state, b.root)
    with store.connection(path, writable=True) as db:
        publish(db)
    current = good(b.cfg, "backup")
    assert current["snapshot"] != previous["snapshot"]
    assert current["archive_database"]["generation"] == "g1"
    assert good(b.cfg, "backup")["status"] == "UNCHANGED"
    restored = good(b.cfg, "restore-test")
    assert restored["archive_database"]["integrity"] == "ok"
    assert restored["archive_database"]["generation"] == "g1"
    assert "archive_database" not in good(b.cfg, "restore-test", previous["snapshot"])


def test_interrupted_migration_preserves_generation(database):
    with store.connection(database, writable=True) as db:
        publish(db)
    code = """
import os, sys
from pathlib import Path
from rt4_online import archive_db as store
def changes():
    yield "CREATE TABLE disposable (id INTEGER PRIMARY KEY)"
    yield "DELETE FROM generation"
    os._exit(74)
with store._open(Path(sys.argv[1]), writable=True) as db:
    store.schema.migrate(db, 1, 2, changes(), ())
"""
    child = subprocess.run([sys.executable, "-c", code, database], timeout=15)
    assert child.returncode == 74
    result = store.inspect(database, verify=True)
    assert result["generation"] == "g1" and result["schema_version"] == 1


def test_sqlite_full_rolls_back(database):
    with pytest.raises(DatabaseError, match="DB_NO_SPACE"):
        with store.connection(database, writable=True) as db:
            pages, = db.execute("PRAGMA page_count").fetchone()
            db.execute(f"PRAGMA max_page_count={pages}")
            db.execute("INSERT INTO registry VALUES (?, zeroblob(1048576))", ("c" * 64,))
    assert store.inspect(database, verify=True)["status"] == "empty"


def test_rejected_runtime_and_existing_database(site, database, monkeypatch):
    def unavailable():
        raise DatabaseError("DB_RUNTIME")

    with monkeypatch.context() as patch:
        patch.setattr(store, "capabilities", unavailable)
        with pytest.raises(DatabaseError, match="DB_RUNTIME"):
            store.initialize(*site)
    assert store.inspect(database, verify=True)["status"] == "empty"


def test_stale_path_refused_before_write(database, tmp_path, monkeypatch):
    original = store.sqlite3.connect
    other = tmp_path / "replacement"
    other.write_bytes(b"untouched")
    other.chmod(0o600)

    def substituted(name, **kwargs):
        db = original(name, **kwargs)
        if "mode=rw" in name:
            os.replace(other, database)
        return db

    monkeypatch.setattr(store.sqlite3, "connect", substituted)
    with pytest.raises(DatabaseError, match="DB_CHANGED"):
        with store.connection(database, writable=True):
            pytest.fail("A substituted file must not be used")
    assert database.read_bytes() == b"untouched"


def test_orphan_journal_and_symlinked_directory(site, tmp_path):
    path = store.location(*site, create=True)
    journal = path.with_suffix(".db-journal")
    journal.write_bytes(b"evidence")
    journal.chmod(0o600)
    with pytest.raises(DatabaseError, match="DB_ORPHAN_JOURNAL"):
        store.initialize(*site)
    assert journal.read_bytes() == b"evidence"
    original = path.parent.rename(tmp_path / "real")
    path.parent.symlink_to(original)
    with pytest.raises(DatabaseError, match="DB_UNSAFE_PATH"):
        store.initialize(*site)


def test_failed_backup_is_not_legacy(local, monkeypatch):
    store.initialize(local.state, local.root)
    path = store.location(local.state, local.root)
    with store.connection(path, writable=True) as db:
        publish(db)
    stage = local.work / "stage"
    stage.mkdir(mode=0o700)
    data = stage / "data"
    data.mkdir(mode=0o700)
    manifest = storage.capture(local.cfg, data)
    (stage / "manifest.json").write_text(json.dumps(manifest))
    image = data / "db/archive.db"
    with pytest.raises(DatabaseError, match="DB_IMAGE_MISMATCH"):
        store.verify_image(image, dict(store.image_identity(manifest["archive_database"]), generation="other"))
    image.write_bytes(b"corrupt")
    with pytest.raises(storage.Failure, match="INVENTORY_MISMATCH"):
        storage.validate_restore(stage, local.work)
    path.write_bytes(b"corrupt")
    with pytest.raises(DatabaseError, match="DB_CORRUPT"):
        storage.capture(local.cfg, local.work)
    assert not (local.work / "db").exists()
