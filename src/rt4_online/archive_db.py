"""Private, explicitly initialized SQLite infrastructure. Never used to serve ZIP requests."""

from contextlib import closing, contextmanager
import errno
from functools import cache
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
from time import monotonic

from . import archive_schema as schema
from .archive_live import publication_lock
from .archive_schema import DatabaseError, transaction

TIMEOUT = 2.0
NAME = "archive.db"
SIDECARS = ("-journal", "-wal", "-shm")


def wal_fixed(version):
    # https://sqlite.org/wal.html#walreset
    return version >= (3, 51, 3) or version in ((3, 44, 6), (3, 50, 7))


@cache
def capabilities():
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA foreign_keys=ON")
            if db.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise DatabaseError("DB_RUNTIME")
            db.execute("SELECT json_valid('{}'), json_type('[]'), json_array_length('[]')")
            return db.execute(
                "SELECT sqlite_version(), sqlite_source_id(), sqlite_compileoption_used('OMIT_WAL')"
            ).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError("DB_RUNTIME") from exc


def runtime():
    version, source, omitted = capabilities()
    return dict(sqlite=version, source_id=source, wal_supported=not omitted and wal_fixed(sqlite3.sqlite_version_info),
                supported_schema=schema.VERSION, busy_timeout_ms=int(TIMEOUT * 1000))


@contextmanager
def diagnostics():
    try:
        yield
    except sqlite3.Error as exc:
        extended = getattr(exc, "sqlite_errorcode", 0)
        if extended == sqlite3.SQLITE_READONLY_ROLLBACK:
            raise DatabaseError("DB_RECOVERY_REQUIRED") from exc
        code = extended & 255
        reason = {sqlite3.SQLITE_BUSY: "DB_BUSY", sqlite3.SQLITE_LOCKED: "DB_BUSY",
                  sqlite3.SQLITE_FULL: "DB_NO_SPACE", sqlite3.SQLITE_READONLY: "DB_READ_ONLY",
                  sqlite3.SQLITE_NOTADB: "DB_CORRUPT", sqlite3.SQLITE_CORRUPT: "DB_CORRUPT",
                  sqlite3.SQLITE_IOERR: "DB_IO", sqlite3.SQLITE_CANTOPEN: "DB_OPEN"}.get(code, "DB_SQL")
        raise DatabaseError(reason) from exc
    except OSError as exc:
        reason = {errno.ENOSPC: "DB_NO_SPACE", errno.EDQUOT: "DB_NO_SPACE", errno.EROFS: "DB_READ_ONLY",
                  errno.EACCES: "DB_PERMISSION", errno.EPERM: "DB_PERMISSION",
                  errno.EAGAIN: "DB_BUSY", errno.ENOENT: "DB_STORAGE_MISSING"}.get(exc.errno, "DB_IO")
        raise DatabaseError(reason) from exc


def private(path, *, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not correct_type:
        raise DatabaseError("DB_UNSAFE_TYPE")
    if info.st_uid != os.geteuid():
        raise DatabaseError("DB_OWNER")
    if stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600):
        raise DatabaseError("DB_PERMISSIONS")
    return info


def location(state, root, *, create=False):
    """Use the pilot's resolved state. Never enumerate or repair other databases."""
    folder = state / "db"
    if not state.is_absolute() or state.resolve() != state or folder.resolve() != folder:
        raise DatabaseError("DB_UNSAFE_PATH")
    if root is not None and (folder.is_relative_to(root.resolve()) or root.resolve().is_relative_to(folder)):
        raise DatabaseError("DB_ARCHIVE_OVERLAP")
    for parent in (folder, *folder.parents):
        if ((parent / ".git").is_file() or (parent / ".git/HEAD").is_file()
                or ((parent / "pyproject.toml").is_file() and (parent / "src/rt4_online").is_dir())):
            raise DatabaseError("DB_REPOSITORY")
    for directory in (state, folder):
        if not private(directory, directory=True) and create:
            directory.mkdir(mode=0o700, parents=directory == state, exist_ok=True)
            if directory.resolve() != directory or not private(directory, directory=True):
                raise DatabaseError("DB_CHANGED")
    return folder / NAME


def files(path):
    if path.resolve() != path:
        raise DatabaseError("DB_UNSAFE_PATH")
    if not private(path.parent, directory=True):
        return None, {}
    main = private(path)
    sides = {suffix: info.st_size for suffix in SIDECARS
             if (info := private(path.with_name(path.name + suffix)))}
    if not main and sides:
        raise DatabaseError("DB_ORPHAN_JOURNAL")
    return main, sides


def create_empty(path):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)


def unchanged(path, original):
    current, _ = files(path)
    if not current or not os.path.samestat(original, current):
        raise DatabaseError("DB_CHANGED")


def configure_journal(db, journal):
    if journal == "wal":
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA wal_autocheckpoint=1000")
    else:
        db.execute("PRAGMA synchronous=EXTRA")
    if db.execute("PRAGMA synchronous").fetchone() != ((2,) if journal == "wal" else (3,)):
        raise DatabaseError("DB_JOURNAL")


@contextmanager
def _open(path, *, writable=False, fresh=False, recovery=None):
    before, sides = files(path)
    if before is None:
        raise DatabaseError("DB_MISSING")
    if not fresh and before.st_size == 0:
        raise DatabaseError("DB_INTERRUPTED")
    capable = runtime()["wal_supported"]
    if not capable and ("-wal" in sides or "-shm" in sides):
        raise DatabaseError("DB_WAL_UNSUPPORTED")
    mode = "rw" if writable else "ro"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=TIMEOUT,
                                 isolation_level=None)) as db:
        unchanged(path, before)
        if recovery is not None and _recovery_pair(path) != recovery:
            raise DatabaseError("DB_CHANGED")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA trusted_schema=OFF")
        query_only = not writable or recovery is not None
        if query_only:
            db.execute("PRAGMA query_only=ON")
        if (db.execute("PRAGMA foreign_keys").fetchone() != (1,)
                or db.execute("PRAGMA temp_store").fetchone() != (2,)
                or (query_only and db.execute("PRAGMA query_only").fetchone() != (1,))):
            raise DatabaseError("DB_RUNTIME")
        if recovery is not None:
            db.execute("PRAGMA synchronous=EXTRA")
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        if recovery is not None and journal != "delete":
            raise DatabaseError("DB_JOURNAL")
        if journal == "wal" and not capable:
            raise DatabaseError("DB_WAL_UNSUPPORTED")
        if journal not in ("delete", "wal"):
            raise DatabaseError("DB_JOURNAL")
        configure_journal(db, journal)
        yield db
        unchanged(path, before)


@contextmanager
def connection(path, *, writable=False):
    """One validated snapshot per caller. No connection survives the context."""
    with diagnostics():
        if writable:
            # Reject unknown formats before opening rw, then recheck under the write lock.
            original, _ = files(path)
            with connection(path):
                pass
            unchanged(path, original)
        with _open(path, writable=writable) as db, transaction(db, write=writable):
            schema.identity(db)
            yield db
            if writable:
                unchanged(path, original)


def verify_contents(db):
    from .archive_summaries import CATALOGUE, unpack

    schema.integrity(db)
    for record in db.execute(CATALOGUE):
        unpack(record)


def inspect(path, *, verify=False):
    start = monotonic()
    with diagnostics():
        result = runtime()
        main, sides = files(path)
        if not main:
            if path.parent.is_dir() and any(path.parent.glob(".archive-init-*")):
                raise DatabaseError("DB_INTERRUPTED")
            return dict(result, status="missing")
        with connection(path) as db:
            if verify:
                verify_contents(db)
            result.update(schema.generation(db), schema_version=schema.VERSION,
                          journal=db.execute("PRAGMA journal_mode").fetchone()[0],
                          synchronous={2: "FULL", 3: "EXTRA"}[db.execute("PRAGMA synchronous").fetchone()[0]],
                          size_bytes=main.st_size, wal_bytes=sides.get("-wal", 0),
                          integrity="ok" if verify else "unchecked")
        result["inspection_seconds"] = round(monotonic() - start, 6)
        return result


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _recovery_pair(path):
    """Pin both names across the read-only probe, rehearsal and final SQLite open."""
    main, sides = files(path)
    if not main or set(sides) != {"-journal"}:
        raise DatabaseError("DB_CHANGED")
    journal = private(path.with_name(NAME + "-journal"))
    if not journal:
        raise DatabaseError("DB_CHANGED")
    return _stamp(main), _stamp(journal)


def _native_rollback(path, pair):
    # The first pager read lets SQLite take its locks and replay the journal.
    # No DDL, DML, manual journal operations or fallback to mode=rwc.
    with _open(path, writable=True, recovery=pair) as db, transaction(db):
        schema.identity(db)
        verify_contents(db)
        return schema.generation(db)


def _rehearse(path, pair):
    """Prove the committed identity on a disposable pair before touching the source."""
    with TemporaryDirectory(dir=path.parent, prefix=".archive-recovery-") as work:
        for name, stamp in zip((NAME, NAME + "-journal"), pair, strict=True):
            target = Path(work) / name
            fd = os.open(path.parent / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as src:
                if _stamp(os.fstat(fd)) != stamp:
                    raise DatabaseError("DB_CHANGED")
                out = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                with os.fdopen(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if _stamp(os.fstat(fd)) != stamp:
                    raise DatabaseError("DB_CHANGED")
        probe = Path(work) / NAME
        return _native_rollback(probe, _recovery_pair(probe))


def recover(state, root):
    """Explicit operator action under the same nonblocking barrier as initialization."""
    from .pilot import require_root

    start = monotonic()
    with diagnostics():
        require_root(root)
        path = location(state, root)
        main, _ = files(path)
        if not main:
            raise DatabaseError("DB_MISSING")
        with publication_lock(root, state / "index.zip", readonly=True):
            unchanged(path, main)
            _, sides = files(path)
            pair = _recovery_pair(path) if set(sides) == {"-journal"} else None
            try:
                report = inspect(path, verify=True)
            except DatabaseError as exc:
                if str(exc) != "DB_RECOVERY_REQUIRED":
                    raise
            else:
                unchanged(path, main)
                return dict(report, recovered=False, recovery_seconds=round(monotonic() - start, 6))

            if not pair or _recovery_pair(path) != pair:
                raise DatabaseError("DB_CHANGED")
            if os.statvfs(path).f_flag & os.ST_RDONLY:
                raise DatabaseError("DB_READ_ONLY")
            expected = _rehearse(path, pair)
            location(state, root)
            if _recovery_pair(path) != pair:
                raise DatabaseError("DB_CHANGED")
            if _native_rollback(path, pair) != expected:
                raise DatabaseError("DB_IMAGE_MISMATCH")
            unchanged(path, main)
            report = inspect(path, verify=True)
            if image_identity(report) != dict(expected, schema_version=schema.VERSION):
                raise DatabaseError("DB_IMAGE_MISMATCH")
            return dict(report, recovered=True, recovery_seconds=round(monotonic() - start, 6))


def initialize(state, root):
    """Publish a complete closed image exactly once under the pilot backup barrier."""
    from .pilot import require_root

    start = monotonic()
    with diagnostics():
        require_root(root)
        path = location(state, root, create=True)
        with publication_lock(root, state / "index.zip", readonly=True):
            folder = private(path.parent, directory=True)
            if files(path)[0]:
                return dict(inspect(path, verify=True), created=False, migration_seconds=0,
                            initialization_seconds=round(monotonic() - start, 6))
            with TemporaryDirectory(dir=path.parent, prefix=".archive-init-") as scratch:
                staged = Path(scratch) / NAME
                create_empty(staged)
                with _open(staged, writable=True, fresh=True) as db:
                    if runtime()["wal_supported"]:
                        if db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                            raise DatabaseError("DB_JOURNAL")
                        configure_journal(db, "wal")
                    migration = monotonic()
                    try:
                        for target in range(1, schema.VERSION + 1):
                            schema.migrate(db, target - 1, target, schema.statements(schema.ddl(target)),
                                           schema.expected(target))
                    except (DatabaseError, sqlite3.Error) as exc:
                        if (getattr(exc, "sqlite_errorcode", 0) & 255) in (
                                sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_BUSY):
                            raise
                        raise DatabaseError("DB_MIGRATION") from exc
                    migration_seconds = round(monotonic() - migration, 6)
                # Exclusive link, never replace an existing file. No handles remain open.
                fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    if not os.path.samestat(folder, os.fstat(fd)) or files(staged)[1] or files(path)[0]:
                        raise DatabaseError("DB_CHANGED")
                    os.link(staged, NAME, dst_dir_fd=fd, follow_symlinks=False)
                    staged.unlink()
                    os.fsync(fd)
                finally:
                    os.close(fd)
            result = inspect(path, verify=True)
            return dict(result, created=True, migration_seconds=migration_seconds,
                        initialization_seconds=round(monotonic() - start, 6))


def verify_image(path, expected):
    """Check a standalone restore independently of the original path and its journals."""
    with diagnostics():
        if files(path)[1]:
            raise DatabaseError("DB_NOT_STANDALONE")
        report = inspect(path, verify=True)
        if report.get("journal") != "delete":
            raise DatabaseError("DB_NOT_STANDALONE")
        actual = image_identity(report)
        if actual != expected:
            raise DatabaseError("DB_IMAGE_MISMATCH")
        return report


def image_identity(report):
    return {key: report[key] for key in ("schema_version", "status", "generation", "registry_digest")
            if key in report}


def backup(path, directory):
    """Write only into a new private staging directory. Never copy a live main file."""
    start = monotonic()
    with diagnostics():
        if directory.resolve() != directory:
            raise DatabaseError("DB_UNSAFE_PATH")
        directory.mkdir(mode=0o700)
        try:
            with TemporaryDirectory(dir=directory) as scratch:
                staged = Path(scratch) / NAME
                create_empty(staged)
                with connection(path) as source, _open(staged, writable=True, fresh=True) as destination:
                    expected = dict(schema.generation(source), schema_version=schema.VERSION)

                    # CPython retries BUSY/LOCKED indefinitely unless the callback aborts.
                    def progress(status, remaining, total):
                        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and monotonic() - start >= TIMEOUT:
                            raise DatabaseError("DB_BUSY")

                    source.backup(destination, pages=256, progress=progress, sleep=0.025)
                    if destination.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                        raise DatabaseError("DB_NOT_STANDALONE")
                verify_image(staged, expected)
                os.link(staged, directory / NAME, follow_symlinks=False)
        except BaseException:
            if not any(directory.iterdir()):
                directory.rmdir()
            raise
        return dict(expected, sqlite=sqlite3.sqlite_version, integrity="ok",
                    backup_seconds=round(monotonic() - start, 6))


def operate(action, state, root):
    if action == "recover":
        return recover(state, root)
    if action == "init":
        return initialize(state, root)
    with diagnostics():
        path = location(state, root)
        if action == "backup-test":
            if not files(path)[0]:
                raise DatabaseError("DB_MISSING")
            with TemporaryDirectory(dir=state) as work:
                folder = Path(work) / "db"
                with publication_lock(root, state / "index.zip", readonly=True):
                    result = backup(path, folder)
                report = verify_image(folder / NAME, image_identity(result))
                report.update(backup_seconds=result["backup_seconds"], standalone=True)
                return report
        if action == "verify":
            from . import archive_shadow as shadow, shadow_validation as validation
            report = inspect(path, verify=True)
            if report.get("generation"):
                with connection(path) as db:
                    if schema.generation(db)["generation"] != report["generation"]:
                        raise DatabaseError("DB_STALE")
                    head = shadow.head(db)
                    if head[0] == shadow.NAMESPACE or db.execute("SELECT 1 FROM physical_file LIMIT 1").fetchone():
                        validation.verify(db, validation.evidence(head))
                        report["projection"] = "verified"
            return report
        return inspect(path)
