"""Operator-only full scans and atomic publication to an initialized B2 index."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from . import archive_db as store, archive_live as live, archive_schema as schema, molecule
from .archive import FLAG_FILENAME
from .shadow_rows import Candidate, NAMESPACE, TABLES, encode, project, require
from .transitions import IDENTIFICATION_POLICY, load_registry

DECODER = "rt4-live-full-v1"


@contextmanager
def directory(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


def inputs(root, index):
    """Match the scanner's scope, including late arrivals, skipped entries and history."""
    h = sha256()
    with directory(root) as folder:
        root_id = live.fingerprint(os.fstat(folder))[:2]
        for path, kind, value in live.walk(folder, descend=live.layout, strict=True):
            if kind == "error":
                stamp = value
            elif kind == "fits" or (kind == "auxiliary" and path.name == FLAG_FILENAME):
                stamp = live.fingerprint(os.stat(path.name, dir_fd=value, follow_symlinks=False))
            else:
                continue
            h.update(encode([str(path), kind, stamp]).encode())
    versions = index.with_name(index.name + ".versions")
    if os.path.lexists(versions):
        store.private(versions, directory=True)
        with directory(versions) as folder:
            for path, kind, fd in live.walk(folder, strict=True):
                require(kind != "error", "DB_HISTORY_PATH")
                if kind != "directory":
                    stamp = live.fingerprint(os.stat(path.name, dir_fd=fd, follow_symlinks=False))
                    h.update(encode([str(path), stamp]).encode())
    zip_stat = live.fingerprint(index.lstat()) if os.path.lexists(index) else None
    return root_id, h.hexdigest(), zip_stat


def metadata(root_id, registry, candidate, policy):
    return (NAMESPACE, encode(root_id), registry.digest, IDENTIFICATION_POLICY, live.FULL_BAND,
            DECODER, encode(policy), encode(dict(digest=candidate.digest(), counts=candidate.counts,
                                                files=candidate.status)))


def head(db):
    return db.execute("""SELECT archive_namespace, root_identity, registry_digest,
                         identification_policy, spectral_policy, decoder_version,
                         provenance_json, validation_json FROM generation""").fetchone()


def install(db, candidate):
    # This schema has no durable access decisions. Refuse any unexpected external data.
    db.execute("DELETE FROM generation")
    for table in reversed(TABLES):
        db.execute(f"DELETE FROM {table}")
    for table in TABLES:
        if candidate.counts[table]:
            columns = len(db.execute(f"SELECT * FROM {table} LIMIT 0").description)
            db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * columns)})", candidate.rows(table))


def verify_rows(db, candidate):
    """Read back every projected column, including eligibility and rejected evidence."""
    for table in TABLES:
        digest = sha256()
        for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            digest.update((encode(row) + "\n").encode())
        require(digest.digest() == candidate.hashes[table].digest(), "DB_SHADOW_" + table.upper())
    mismatch = db.execute("""
        SELECT 1 FROM member m JOIN physical_file f ON f.path=m.path
        JOIN dataset d USING(dataset_id) JOIN transition t ON d.line_id=t.line_id
        LEFT JOIN product_location l ON l.live_path=m.path
        LEFT JOIN product p ON p.product_id=m.product_id
        LEFT JOIN observation o USING(obs_id)
        WHERE l.product_id IS NULL OR f.fits_object IS NOT d.fits_object OR f.line_id IS NOT d.line_id
           OR f.mjd_utc IS NOT m.mjd_utc OR o.mjd_utc IS NOT m.mjd_utc OR t.band_id IS NOT d.band_id
           OR f.freq_hz IS NOT p.declared_rest_hz OR f.sha256 IS NOT p.sha256 LIMIT 1
    """).fetchone()
    require(not mismatch)
    require(dict(db.execute("SELECT dataset_id, sum(excluded) FROM member GROUP BY dataset_id"))
            == candidate.masks, "DB_FLAG_MASK")
    schema.integrity(db)


def publish(db, token, candidate, values, times):
    require(schema.generation(db)["generation"] == token, "DB_STALE")
    for kind, name, _, _ in schema.expected():
        if kind == "table" and name not in TABLES and name != "generation":
            require(not db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone(), "DB_UNMANAGED_DATA")
    changed = head(db) != values
    if changed:
        start = monotonic()
        if db.execute("SELECT 1 FROM physical_file LIMIT 1").fetchone():
            require(candidate.counts["physical_file"], "DB_EMPTY_SCAN")
        if db.execute("SELECT 1 FROM membership LIMIT 1").fetchone():
            require(candidate.status["accepted"] or candidate.readable, "DB_UNREADABLE_SCAN")
        install(db, candidate)
        stamp = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO generation VALUES (1,?,?,NULL,?,?,?,?,?,?,?,?,?)",
                   (uuid4().hex, token, stamp, *values))
        times["insert_with_indexes"] = monotonic() - start
    start = monotonic()
    verify_rows(db, candidate)
    times["verify"] = monotonic() - start
    return changed, schema.generation(db)["generation"]


def build(state, root, origin=None):
    """No ZIP read. Only the generation stamp and pending markers coordinate with live."""
    from .pilot import require_root

    start = monotonic()
    times = {}
    require_root(root)
    with store.diagnostics(), ExitStack() as stack:
        path = store.location(state, root)
        original, _ = store.files(path)
        require(original, "DB_MISSING")
        index = state / "index.zip"
        stack.enter_context(live.refresh_lock(index))
        with live.publication_lock(root, index, readonly=True):
            token = store.inspect(path, verify=True)["generation"]
            registry = load_registry()
            policy = molecule.policy(registry)
            initial = inputs(root, index)
        candidate = Candidate(stack, path.parent)
        sidecars = {}
        times["capture"] = monotonic() - start
        scan = monotonic()
        with directory(root) as fd, TemporaryDirectory(dir=state) as work:
            cache, entries, review, stats, _, flag_stats = live.scan(
                fd, Path(work) / "observation.fits", {}, registry, False, sidecars_out=sidecars)
        times["scan"] = monotonic() - scan
        scan = monotonic()
        project(candidate, root, index, registry, cache, entries, review, sidecars, flag_stats, times, origin)
        del cache, entries, review, sidecars
        values = metadata(initial[0], registry, candidate, policy)
        times["projection"] = monotonic() - scan
        staged = sum(stream.tell() for stream in candidate.streams.values())

        def recheck():
            require(inputs(root, index) == initial and molecule.policy(load_registry()) == policy, "DB_STALE")
            store.location(state, root)
            store.unchanged(path, original)

        with live.publication_lock(root, index, readonly=True):
            recheck()
            start_tx = monotonic()
            with store.connection(path, writable=True) as db:
                changed, result = publish(db, token, candidate, values, times)
                recheck()
                commit = monotonic()
            times["commit"] = monotonic() - commit
            times["transaction"] = monotonic() - start_tx
            report = store.inspect(path)
            require(report["generation"] == result, "DB_STALE")
        times["total"] = monotonic() - start
        return dict(report, integrity="ok", published=changed, base=token, scan=stats, rows=candidate.counts,
                    files=candidate.status, candidate_bytes=staged, digest=candidate.digest(),
                    seconds={name: round(value, 6) for name, value in times.items()})
