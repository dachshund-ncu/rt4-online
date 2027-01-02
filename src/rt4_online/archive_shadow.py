"""Operator-only scans and atomic publication to an initialized B2 index."""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from time import monotonic
from typing import NamedTuple
from uuid import uuid4

from . import archive_db as store, archive_history as history, archive_live as live
from . import archive_schema as schema, molecule, shadow_validation as validation
from .archive_pilot import InputChanged
from .shadow_rows import Candidate, NAMESPACE, TABLES, encode, key, project, require, row_hash, table_hash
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
        self.sources = {}
        self.devices = set()

    def observe(self, name, kind, stamp):
        source = name.partition("/")[0]
        if source not in self.sources:
            self.sources[source] = sha256()
        if kind == "fits":
            self.devices.add(stamp[0])
        if isinstance(stamp, list):
            raw = pack(">QQQqq", *stamp)
        else:
            raw = encode(stamp).encode()
        # Names never contain NUL. Each directory is visited in sorted DFS order.
        self.sources[source].update(os.fsencode(name) + b"\0" + kind.encode() + b"\0" + raw)

    def digest(self):
        return {k: v.hexdigest() for k, v in self.sources.items()}


class Inputs(NamedTuple):
    root_id: list
    inventory: dict
    devices: list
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
    return Inputs(root_id, inventory.digest(), sorted(inventory.devices), zip_stat, stamps,
                  history.discover(origin or root, index))


def history_stamp(initial):
    # The container mtime guards in-flight changes, but is not a receipt.
    files = iter(initial.versions.items())
    next(files, None)
    return key([(str(p), stamp) for p, stamp in files],
               [(tx.transaction, tx.outcome, tx.evidence) for tx in initial.transactions])


def metadata(initial, registry, candidate, policy):
    fields = (NAMESPACE, encode(initial.root_id), registry.digest, IDENTIFICATION_POLICY, live.FULL_BAND,
              DECODER, encode(policy))
    proof = dict(format=3, digest=candidate.digest(), counts=candidate.counts, files=candidate.status,
                 history=candidate.history, parts=candidate.partitions(), unlocated=candidate.unlocated,
                 inventory=initial.inventory, devices=initial.devices, readable=candidate.readable,
                 versions=history_stamp(initial))
    if candidate.incomplete:
        proof["incomplete"] = sorted(candidate.incomplete)
    if candidate.review_counts:
        proof["review"] = candidate.review_counts
    if candidate.history_issues:
        proof["issues"] = candidate.history_issues
    proof["check"] = key(fields, proof)
    return (*fields, encode(proof))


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
    verify_members(db, candidate.masks)
    schema.integrity(db)


def verify_members(db, masks, *, selected=False):
    condition = "m.dataset_id IN (SELECT value FROM json_each(?)) AND " if selected else ""
    params = (encode(list(masks)),) if selected else ()
    mismatch = db.execute(f"""
        SELECT 1 FROM member m JOIN physical_file f ON f.path=m.path
        JOIN dataset d USING(dataset_id) JOIN transition t ON d.line_id=t.line_id
        LEFT JOIN product_location l ON l.live_path=m.path
        LEFT JOIN product p ON p.product_id=m.product_id
        LEFT JOIN observation o USING(obs_id)
        WHERE {condition}(l.product_id IS NULL OR f.fits_object IS NOT d.fits_object OR f.line_id IS NOT d.line_id
           OR f.mjd_utc IS NOT m.mjd_utc OR o.mjd_utc IS NOT m.mjd_utc OR t.band_id IS NOT d.band_id
           OR f.freq_hz IS NOT p.declared_rest_hz OR f.sha256 IS NOT p.sha256) LIMIT 1
    """, params).fetchone()
    require(not mismatch)
    condition = "WHERE dataset_id IN (SELECT value FROM json_each(?))" if selected else ""
    actual = db.execute(f"SELECT dataset_id, sum(excluded) FROM member {condition} GROUP BY dataset_id", params)
    require(dict(actual) == masks, "DB_FLAG_MASK")


def publish(db, token, candidate, values, times):
    require(schema.generation(db)["generation"] == token, "DB_STALE")
    for kind, name, _, _ in schema.expected():
        if kind == "table" and name not in TABLES and name != "generation":
            require(not db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone(), "DB_UNMANAGED_DATA")
    prior_changes = db.total_changes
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
    if candidate.incremental:
        candidate.verify(db)
        expected = 2 + sum(sum(row.values()) for row in candidate.changes().values()) if changed else 0
        require(db.total_changes - prior_changes == expected, "DB_INVALID_DELTA")
        require(head(db) == values, "DB_INVALID_DELTA")
    else:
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
        store.private(validation.certificate(path))
        index = state / "index.zip"
        stack.enter_context(live.refresh_lock(index))
        with live.publication_lock(root, index, readonly=True):
            locked = monotonic()
            if incremental:
                with store.connection(path) as db:
                    token = schema.generation(db)["generation"]
            else:
                token = store.inspect(path, verify=True)["generation"]
            registry = load_registry()
            policy = molecule.policy(registry)
            versions = (DECODER, live.FULL_BAND, IDENTIFICATION_POLICY)
        times["capture_lock"] = monotonic() - locked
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
            options.update(reuse=reusable, delta=candidate)
            times["load_cache"] = monotonic() - start_cache
        else:
            candidate = Candidate(stack, path.parent)
        sidecars = {}
        times["capture"] = monotonic() - start
        scan = monotonic()
        scanned = Inventory()

        def check_scan():
            require(list(scanned.digest().items()) == list(initial.inventory.items()), "DB_STALE")

        if incremental:
            candidate.check_scan = check_scan
        with TemporaryDirectory(dir=state) as work, stable_inputs(), directory(root) as fd:
            require(live.fingerprint(os.fstat(fd))[:2] == initial.root_id, "DB_STALE")
            cache, entries, review, stats, _, flag_stats = live.scan(
                fd, Path(work) / "observation.fits", previous, registry, False,
                sidecars_out=sidecars, observe=scanned.observe, timings=times, **options)
        check_scan()
        times["scan"] = monotonic() - scan
        times["discovery"] = times["scan"] - times["classification"] - times["decode"]
        scan = monotonic()
        extra = {}
        if incremental:
            extra["summaries"] = candidate.reconcile(cache, entries, flag_stats, stats, times)
        with stable_inputs():
            project(candidate, root, index, registry, cache, entries, review, sidecars, flag_stats, times, initial, **extra)
        if incremental:
            candidate.finish(stats)
        del cache, entries, review, sidecars, flag_stats
        values = (candidate.base if incremental and candidate.unchanged
                  else metadata(initial, registry, candidate, policy))
        times["projection"] = monotonic() - scan
        staged = sum(stream.tell() for stream in candidate.streams.values())

        def recheck(stage):
            check = monotonic()
            with stable_inputs():
                current = inputs(root, index, origin)
                require(current == initial and list(current.inventory) == list(initial.inventory), "DB_STALE")
                require(molecule.policy(load_registry()) == policy, "DB_STALE")
                require((DECODER, live.FULL_BAND, IDENTIFICATION_POLICY) == versions, "DB_STALE")
                live.require_no_pending(index)
            store.location(state, root)
            store.unchanged(path, original)
            times[stage] = monotonic() - check

        planned = not incremental or candidate.base != values
        recheck("publication_inputs")
        with live.publication_lock(root, index, readonly=True):
            locked = monotonic()
            with store.connection(path, writable=planned) as db:
                start_tx = monotonic()
                store.unchanged(path, original)
                if incremental:
                    require(head(db) == candidate.base and validation.stamp(path) == candidate.start_stamp, "DB_STALE")
                changed, result = publish(db, token, candidate, values, times)
                recheck("commit_inputs")
                commit = monotonic()
            times["commit"] = monotonic() - commit
            times["transaction"] = monotonic() - start_tx
            committed = validation.stamp(path)
            report = store.inspect(path)
            require(report["generation"] == result, "DB_STALE")
        times["publication_lock"] = monotonic() - locked
        if changed or not incremental or candidate.full_check:
            proof_time = monotonic()
            try:
                validation.remember(path, result, committed)
            except OSError:
                # The transaction has already committed. No valid shortcut is
                # needed for correctness. Report a required full check on retry.
                report["certificate"] = "unavailable"
            times["certificate"] = monotonic() - proof_time
        times["total"] = monotonic() - start
        if incremental:
            changes = candidate.changes()
            changes["generation"] = dict(inserted=int(changed), updated=0, deleted=int(changed))
            report.update(validation="full" if candidate.full_check else "certified",
                          scope="archive" if candidate.scope is None else len(candidate.scope),
                          invalidation=candidate.reasons, loaded=candidate.loaded,
                          audited=candidate.reclassified - candidate.audit_reused,
                          changes=changes, affected=len(candidate.affected), summaries=candidate.recomputed,
                          history_proofs_removed=len(candidate.proofs - candidate.history.keys()))
        return dict(report, mode="incremental" if incremental else "full",
                    history_issues=candidate.history_issues, history_decoded=candidate.history_decoded,
                    reclassified=candidate.reclassified if incremental else stats["fits_files"],
                    integrity="ok", published=changed, base=token, scan=stats, rows=candidate.counts,
                    files=candidate.status, candidate_bytes=staged, digest=candidate.digest(),
                    seconds={name: round(value, 6) for name, value in times.items()})
