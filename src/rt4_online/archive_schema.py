"""The rebuildable archive database. DDL and identity change in one transaction."""

from contextlib import closing, contextmanager
from functools import cache
from pathlib import Path
import sqlite3

APPLICATION_ID = 0x52543441  # RT4A
VERSION = 2


@cache
def ddl(version=VERSION):
    return Path(__file__).with_name(f"archive_schema_v{version}.sql").read_text(encoding="utf-8")


class DatabaseError(ValueError):
    """Fixed diagnostic codes safe for maintenance reports."""


@contextmanager
def transaction(db, *, write=False):
    """Own the whole transaction, including rollback on cancellation or failed COMMIT."""
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield db
        db.execute("COMMIT")
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")


def objects(db):
    return tuple(db.execute("""
        SELECT type, name, tbl_name, sql FROM sqlite_schema
        WHERE name NOT GLOB 'sqlite_stat[0-9]*' ORDER BY type, name
    """))


@cache
def expected(version=VERSION):
    # Compare SQL as stored by this runtime, including constraints, triggers and views.
    with closing(sqlite3.connect(":memory:")) as template:
        template.execute("PRAGMA foreign_keys=ON")
        for step in range(1, version + 1):
            template.executescript(ddl(step))
        return objects(template)


def identity(db, version=VERSION, schema=None):
    if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        raise DatabaseError("DB_IDENTITY")
    actual = db.execute("PRAGMA user_version").fetchone()[0]
    if actual != version:
        error = DatabaseError("DB_UNSUPPORTED_VERSION")
        error.schema_version = actual
        raise error
    if objects(db) != (expected(version) if schema is None else schema):
        raise DatabaseError("DB_SCHEMA")


def integrity(db):
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise DatabaseError("DB_CORRUPT")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise DatabaseError("DB_FOREIGN_KEYS")


def generation(db):
    row = db.execute("""
        SELECT g.token, g.registry_digest, r.digest FROM generation g
        LEFT JOIN registry r ON g.registry_digest = r.digest
    """).fetchone()
    if row is None:
        # Only the canonical schema can reach this point. Partial imports are not empty.
        for kind, name, _, _ in expected():
            if kind == "table" and db.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone():
                raise DatabaseError("DB_NO_GENERATION")
        return {"status": "empty", "generation": None}
    token, digest, registry = row
    if not isinstance(token, str) or not token.strip() or registry != digest:
        raise DatabaseError("DB_GENERATION")
    return {"status": "published", "generation": token, "registry_digest": digest}


def statements(script):
    # complete_statement keeps semicolons inside trigger bodies together.
    sql = ""
    for line in script.splitlines(keepends=True):
        sql += line
        if sqlite3.complete_statement(sql):
            yield sql
            sql = ""
    if sql.strip():
        raise DatabaseError("DB_INCOMPLETE_DDL")


def migrate(db, source, target, changes, schema):
    """Apply one trusted adjacent step. Only initialize calls this on fresh private staging images."""
    with transaction(db, write=True):
        if source:
            identity(db, source)
        elif (objects(db) or db.execute("PRAGMA application_id").fetchone()[0]
              or db.execute("PRAGMA user_version").fetchone()[0]):
            raise DatabaseError("DB_IDENTITY")
        if target != source + 1:
            raise DatabaseError("DB_UNSUPPORTED_VERSION")
        for sql in changes:
            db.execute(sql)
        db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        db.execute(f"PRAGMA user_version={target}")
        identity(db, target, schema)
        integrity(db)
