"""Persisted, restart-safe validation of the inactive archive projection."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

from . import archive_db as store
from .shadow_rows import TABLES, Partitions, encode, key, require, row_hash

# Prefix ranges use the existing BINARY path keys. '/' immediately precedes '0'.
RANGE = ">=s.value||'/' AND t.{field}<s.value||'0'"
KINDS = "('warning','review','skipped','flag','location','molecule')"


def records(db, scope, unlocated):
    """Stream all rows for verification, or use indexed batches for a closed set of sources."""
    def query(table, field=None, ids=None):
        if scope is None or field is None:
            yield from db.execute(f"SELECT * FROM {table}")
        elif ids is not None:
            if ids:
                yield from db.execute(f"SELECT t.* FROM {table} t WHERE t.{field} IN (SELECT value FROM json_each(?))",
                                      (encode(list(ids)),))
        else:
            extra = " AND t.kind IN " + KINDS if table == "finding" else ""
            bounds = RANGE.format(field=field)
            yield from db.execute(f"SELECT t.* FROM json_each(?) s CROSS JOIN {table} t "
                                  f"WHERE t.{field}{bounds}{extra}", (encode(sorted(scope)),))

    for table in TABLES[:5]:
        for row in query(table):
            yield "", table, row
    datasets = {}
    for row in query("dataset", "directory", scope):
        datasets[row[0]] = row[4]
        yield row[4], "dataset", row
    for table in ("dataset_summary", "dataset_flag"):
        for row in query(table, "dataset_id", datasets):
            yield datasets[row[0]], table, row
    for table, field, idx in (("flag_list", "path", 0), ("flag_record", "list_path", 0),
                              ("membership", "path", 1)):
        for row in query(table, field):
            yield row[idx].partition("/")[0], table, row

    active = {}
    for row in query("physical_file", "path"):
        source = row[0].partition("/")[0]
        if row[10]:
            active[row[10]] = source
        yield source, "physical_file", row

    # An observation is rooted at its active path, including a withheld version
    # whose chain has no serving product_location.
    observations = {}
    if active:
        for product, obs in db.execute("SELECT product_id, obs_id FROM product "
                                       "WHERE product_id IN (SELECT value FROM json_each(?))",
                                       (encode(list(active)),)):
            observations[obs] = active[product]
    products = {}
    for row in query("observation", "obs_id", observations):
        yield observations[row[0]], "observation", row
    for row in query("product", "obs_id", observations):
        products[row[0]] = observations[row[1]]
        yield products[row[0]], "product", row
    for table in ("alias", "product_location"):
        for row in query(table, "product_id", products):
            yield products[row[0]], table, row
    if scope is not None:
        # A skipped symlink or unsupported entry can itself be at the root.
        for row in db.execute(f"SELECT * FROM finding WHERE kind IN {KINDS} "
                              "AND path IN (SELECT value FROM json_each(?))", (encode(sorted(scope)),)):
            yield row[1], "finding", row
    for row in query("finding", "path"):
        source = row[1].partition("/")[0] if row[1] else unlocated[str(row[0])]
        yield source, "finding", row
    if scope is not None:
        ids = [int(i) for i, folder in unlocated.items() if not folder or folder in scope]
        for row in query("finding", "finding_id", ids):
            yield unlocated[str(row[0])], "finding", row


def verify(db, proof):
    parts, counts = Partitions(), Counter()
    try:
        for source, table, row in records(db, None, proof["unlocated"]):
            parts.record(source, table, row_hash(row))
            counts[table] += 1
        require(parts.digests() == proof["parts"] and counts == proof["counts"], "DB_INVALID_BASE")
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise store.DatabaseError("DB_INVALID_BASE") from exc


def evidence(head):
    try:
        proof = json.loads(head[-1])
        require(proof.get("format") == 3, "DB_BUILD_REQUIRED")
        check = proof.pop("check")
        require(key(head[:-1], proof) == check and proof["digest"] == key(proof["parts"], proof["history"]),
                "DB_INVALID_BASE")
        require(isinstance(proof["history"], dict) and all(type(v) is bool for v in proof["history"].values()),
                "DB_INVALID_BASE")
        return proof
    except store.DatabaseError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise store.DatabaseError("DB_INVALID_BASE") from exc


def stamp(path):
    main, sides = store.files(path)
    require(main, "DB_CHANGED")
    wal = store.private(path.with_name(path.name + "-wal"))
    return (store._stamp(main), store._stamp(wal) if wal and wal.st_size else None,
            sides.get("-journal", 0))


# Closing a separately opened database fd would release this process's POSIX
# locks, including a caller's existing reader. Isolate that fd in a short-lived
# interpreter without site startup. Never parse SQLite pages or read a live WAL.
_HASH = """
from hashlib import file_digest
import os, sys
with os.fdopen(os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
    print(file_digest(stream, "sha256").hexdigest())
"""


def image(path, before):
    result = subprocess.run([sys.executable, "-I", "-S", "-c", _HASH, str(path)],
                            capture_output=True, text=True)
    require(result.returncode == 0 and stamp(path) == before, "DB_CHANGED")
    return result.stdout.strip()


def certificate(path):
    return path.with_name("archive.db.verified")


def matches(path, token, before):
    target = certificate(path)
    if before[1:] != (None, 0) or not store.private(target):
        return False
    with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        saved = stream.read(1024)
    return saved == encode([token, before, image(path, before)]).encode()


def remember(path, token, before):
    """Disposable proof only. Loss or interruption requires full validation on next use."""
    if before[1:] != (None, 0):
        return
    target = certificate(path)
    store.private(target)
    raw = encode([token, before, image(path, before)]).encode()
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(raw)
            temp.flush()
            os.replace(name, target)
        finally:
            name.unlink(missing_ok=True)
