"""Operator-only scans and atomic publication to an initialized B2 index."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import NamedTuple
from uuid import uuid4

from . import archive_db as store, archive_history as history, archive_live as live
from . import archive_schema as schema, molecule
from .archive_pilot import InputChanged
from .shadow_rows import Candidate, NAMESPACE, TABLES, encode, project, require, row_hash, table_hash
from .transitions import IDENTIFICATION_POLICY, load_registry

DECODER = "rt4-live-full-v1"


@contextmanager
def directory(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd
    finally:
        os.close(fd)


class Inventory:
    """Stream evidence in strict walk order, before classification and flag parsing."""

    def __init__(self):
        self._hash = sha256()

    def observe(self, name, kind, stamp):
        self._hash.update(encode([name, kind, stamp]).encode())

    def digest(self):
        return self._hash.digest()


class Inputs(NamedTuple):
    root_id: list
    inventory: bytes
    zip_stat: list | None
    versions: dict
    transactions: list


@contextmanager
def stable_inputs():
    try:
        yield
    except (InputChanged, FileNotFoundError, live.ArchiveConfigError) as exc:
        raise schema.DatabaseError("DB_STALE") from exc


@stable_inputs()
def inputs(root, index, origin=None):
    inventory = Inventory()
    with directory(root) as folder:
        root_id = live.fingerprint(os.fstat(folder))[:2]
        for _ in live.discovery(folder, inventory.observe):
            pass
    versions = index.with_name(index.name + ".versions")
    stamps = {}
    if os.path.lexists(versions):
        store.private(versions, directory=True)
        with directory(versions) as folder:
            stamps[versions] = live.fingerprint(os.fstat(folder))
            for path, kind, fd in live.walk(folder, strict=True):
                require(kind != "error", "DB_HISTORY_PATH")
                if kind != "directory":
                    info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
                    stamps[versions / path] = live.fingerprint(info)
    zip_stat = live.fingerprint(index.lstat()) if os.path.lexists(index) else None
    return Inputs(root_id, inventory.digest(), zip_stat, stamps, history.discover(origin or root, index))


def metadata(root_id, registry, candidate, policy):
    return (NAMESPACE, encode(root_id), registry.digest, IDENTIFICATION_POLICY, live.FULL_BAND,
            DECODER, encode(policy), encode(dict(digest=candidate.digest(), counts=candidate.counts,
                                                files=candidate.status, history=candidate.history, format=2)))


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
        rows = db.execute(f"SELECT * FROM {table}")
        require(table_hash(row_hash(row) for row in rows) == table_hash(candidate.hashes[table]),
                "DB_SHADOW_" + table.upper())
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
        if candidate.incremental:
            candidate.apply(db)
        else:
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
    return _run(state, root, origin, incremental=False)


def refresh(state, root, origin=None):
    """Incremental projection only. Never bootstrap from an unknown or empty base."""
    return _run(state, root, origin, incremental=True)


def _run(state, root, origin, *, incremental):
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
            versions = (DECODER, live.FULL_BAND, IDENTIFICATION_POLICY)
            check = monotonic()
            initial = inputs(root, index, origin)
            times["initial_inputs"] = monotonic() - check
        previous, options = {}, {}
        if incremental:
            from .archive_delta import Delta, reusable
            start_cache = monotonic()
            try:
                candidate = Delta(path, original, token, initial, policy)
            except schema.DatabaseError:
                raise
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise schema.DatabaseError("DB_INVALID_BASE") from exc
            previous = candidate.cache
            options["reuse"] = reusable
            times["load_cache"] = monotonic() - start_cache
        else:
            candidate = Candidate(stack, path.parent)
        sidecars = {}
        times["capture"] = monotonic() - start
        scan = monotonic()
        scanned = Inventory()
        with TemporaryDirectory(dir=state) as work, stable_inputs(), directory(root) as fd:
            require(live.fingerprint(os.fstat(fd))[:2] == initial.root_id, "DB_STALE")
            cache, entries, review, stats, _, flag_stats = live.scan(
                fd, Path(work) / "observation.fits", previous, registry, False,
                sidecars_out=sidecars, observe=scanned.observe, timings=times, **options)
        require(scanned.digest() == initial.inventory, "DB_STALE")
        times["scan"] = monotonic() - scan
        times["discovery"] = times["scan"] - times["classification"] - times["decode"]
        scan = monotonic()
        extra = {}
        if incremental:
            extra["summaries"] = candidate.reconcile(cache, entries, flag_stats, stats, times)
        with stable_inputs():
            project(candidate, root, index, registry, cache, entries, review, sidecars, flag_stats, times, initial, **extra)
        del cache, entries, review, sidecars, flag_stats
        values = metadata(initial.root_id, registry, candidate, policy)
        times["projection"] = monotonic() - scan
        staged = sum(stream.tell() for stream in candidate.streams.values())

        def recheck(stage):
            check = monotonic()
            with stable_inputs():
                require(inputs(root, index, origin) == initial, "DB_STALE")
                require(molecule.policy(load_registry()) == policy, "DB_STALE")
                require((DECODER, live.FULL_BAND, IDENTIFICATION_POLICY) == versions, "DB_STALE")
                live.require_no_pending(index)
            store.location(state, root)
            store.unchanged(path, original)
            times[stage] = monotonic() - check

        planned = not incremental or candidate.base != values
        with live.publication_lock(root, index, readonly=True):
            locked = monotonic()
            recheck("publication_inputs")
            with store.connection(path, writable=planned) as db:
                start_tx = monotonic()
                store.unchanged(path, original)
                if incremental:
                    require(head(db) == candidate.base, "DB_STALE")
                changed, result = publish(db, token, candidate, values, times)
                recheck("commit_inputs")
                commit = monotonic()
            times["commit"] = monotonic() - commit
            times["transaction"] = monotonic() - start_tx
            report = store.inspect(path)
            require(report["generation"] == result, "DB_STALE")
        times["publication_lock"] = monotonic() - locked
        times["total"] = monotonic() - start
        if incremental:
            changes = candidate.changes()
            changes["generation"] = dict(inserted=int(changed), updated=0, deleted=int(changed))
            report.update(changes=changes, affected=len(candidate.affected), summaries=candidate.recomputed,
                          history_proofs_removed=len(candidate.proofs - candidate.history.keys()))
        return dict(report, mode="incremental" if incremental else "full",
                    history_issues=candidate.history_issues, history_decoded=candidate.history_decoded,
                    reclassified=stats["fits_files"],
                    integrity="ok", published=changed, base=token, scan=stats, rows=candidate.counts,
                    files=candidate.status, candidate_bytes=staged, digest=candidate.digest(),
                    seconds={name: round(value, 6) for name, value in times.items()})
