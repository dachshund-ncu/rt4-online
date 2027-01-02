"""Differential checks only. Reopen the persisted database and the independent ZIP v2."""

from collections import Counter, defaultdict
from contextlib import ExitStack
from io import BytesIO
import json
import os
from pathlib import Path
from time import monotonic
from zipfile import BadZipFile, ZipFile

from . import archive_db as store, archive_live as live, archive_pilot as reader, archive_schema as schema
from . import archive_shadow as shadow, molecule
from .archive import ArchiveConfigError, FLAG_FILENAME, approved_dataset, validate_entry
from .archive_index import Generation, MappingSnapshot
from .archive_matching import evidence
from .archive_summaries import CATALOGUE, build_summaries, unpack
from .datasets import ViewerError
from .flags import exclusions
from .shadow_rows import Candidate, TABLES, key, project, require, row_hash, table_hash
from .transitions import load_registry, published_registry


class Checks:
    def __init__(self):
        self.errors = Counter()
        self.examples = defaultdict(list)

    def check(self, category, ok, identifier):
        if not ok:
            self.errors[category] += 1
            if len(self.examples[category]) < 4:
                self.examples[category].append(identifier)


def check_rows(db, candidate, table, checks):
    """Report changed columns by primary key, independent of physical SQL order."""
    query = f"SELECT * FROM {table}"
    if table_hash(row_hash(row) for row in db.execute(query)) == table_hash(candidate.hashes[table]):
        return
    columns = list(db.execute(f"PRAGMA table_info({table})"))
    positions = [i for i, *_, pk in columns if pk]

    def identity(row):
        return tuple(row[i] for i in positions)

    # Only materialize the failing table for diagnostics. Keep paths and data private.
    stored = {identity(row): row for row in db.execute(query)}
    for wanted in candidate.rows(table):
        identifier = identity(wanted)
        found = stored.pop(identifier, None)
        if found is None:
            checks.check(table, False, dict(missing=key(identifier)))
        elif row_hash(wanted) != row_hash(found):
            fields = [c[1] for c, a, b in zip(columns, wanted, found, strict=True) if a != b]
            checks.check(table, False, dict(row=key(identifier), columns=fields))
    for identifier in stored:
        checks.check(table, False, dict(unexpected=key(identifier)))


def sidecars(root):
    source, stamps, names = {}, {}, {}
    with shadow.directory(root) as folder:
        for path, kind, fd in live.walk(folder, descend=live.layout, strict=True):
            if kind != "auxiliary" or path.name != FLAG_FILENAME or not live.supported_path(path, str(path)):
                continue
            stamps[str(path)] = live.fingerprint(os.stat(path.name, dir_fd=fd, follow_symlinks=False))
            try:
                record, raw = reader.read_sidecar(fd, path)
            except (PermissionError, ValueError):
                continue
            source[path.parent] = record, raw
            try:
                names[str(path)] = exclusions(BytesIO(raw))
            except ViewerError:
                names[str(path)] = None
    return source, stamps, names


def members(db, dataset, registry):
    rows, mask = [], []
    for path, mjd, size, digest, spectrum, cards, validation, excluded in db.execute("""
        SELECT m.path,m.mjd_utc,m.size_bytes,m.sha256,f.spectral_sha256,f.cards_json,
               f.validation_json,m.excluded FROM member m JOIN physical_file f ON f.path=m.path
        WHERE m.dataset_id=? ORDER BY m.mjd_utc,m.path
    """, (dataset,)):
        raw = dict(path=path, mjd_utc=mjd, size_bytes=size, sha256=digest,
                   **json.loads(cards), **json.loads(validation)["decoded"])
        if spectrum is not None:
            raw["spectral_sha256"] = spectrum
        row = registry.classify(raw, path.split("/", 2)[1])
        del row["reasons"]
        rows.append(row)
        mask.append(bool(excluded))
    return rows, mask


def catalogue(db, root, zipped, info, registry, names, checks):
    """Independently reconstruct ordered members and B1 summaries from SQL joins."""
    listing = info["datasets"]
    sql = dict(db.execute("SELECT dataset_id, fits_object FROM dataset ORDER BY fits_object,line_id,dataset_id"))
    checks.check("dataset_order", list(sql) == list(listing), "dataset")
    entries, samples, summaries = [], {}, {}
    persisted = {row[0]: unpack(row) for row in db.execute(CATALOGUE)}
    counts = Counter()
    choices = {}, {}
    for dataset, summary in listing.items():
        entry = json.loads(zipped.read(f"datasets/{dataset}.json"))
        entry["excluded_count"] = summary["excluded_count"]
        validate_entry(entry, live=True)
        entries.append(entry)
        summaries.update(build_summaries({dataset: entry}, [dataset]))
        checks.check("zip_summary", persisted.get(dataset) == summaries[dataset], dataset)
        rows, actual = members(db, dataset, registry)
        reference = entry["observations"]
        side = entry.get("flag_file", {}).get("path")
        labels = names.get(side) or set()
        expected = [Path(row["path"]).name in labels for row in reference]
        checks.check("exclusions", expected == actual and sum(expected) == summary["excluded_count"], dataset)
        counts["excluded"] += sum(actual)
        counts["included"] += len(actual) - sum(actual)
        checks.check("membership", [r["path"] for r in reference] == [r["path"] for r in rows], dataset)
        checks.check("fits_metadata", reference == rows, dataset)
        if dataset not in sql or not rows:
            continue
        label, line, folder, band = db.execute("""
            SELECT fits_object,line_id,directory,band_id FROM dataset WHERE dataset_id=?
        """, (dataset,)).fetchone()
        rebuilt = reader.dataset(label, line, rows)
        flag = db.execute("""SELECT f.path,f.sha256,f.fingerprint_json FROM dataset_flag d
                             JOIN flag_list f ON f.path=d.list_path WHERE d.dataset_id=?""", (dataset,)).fetchone()
        rebuilt["excluded_count"] = sum(actual)
        if flag:
            rebuilt["flag_file"] = dict(path=flag[0], sha256=flag[1], size_bytes=json.loads(flag[2])[2])
        checks.check("dataset", entry == rebuilt and summary == dict(
            object=label, transition=line, observation_count=len(rows), band=f"{folder}/{band}",
            excluded_count=sum(actual)), dataset)
        if entry == rebuilt:
            for dest, item, count in zip(choices, (entry, rebuilt), (sum(expected), sum(actual)), strict=True):
                dest[dataset] = approved_dataset(root, item, {}, excluded_count=count, registry=registry)
            materialized = persisted[dataset]
            for dest in choices:
                view = dest[dataset]
                checks.check("member_summary", view.filter_summary() == materialized.filter_summary()
                             and view.upload_folder == materialized.upload_folder
                             and view.collection_key == materialized.collection_key
                             and view.source_label == materialized.source_label, dataset)
        # Discard duplicated HDU dictionaries after this dataset has been checked.
        entry["observations"] = [{k: row[k] for k in ("path", "size_bytes", "sha256", "mjd_utc")}
                                 for row in reference]

    reference, actual = (MappingSnapshot(mapping, Generation(None, "")) for mapping in choices)
    checks.check("overview", reference.catalogue() == actual.catalogue(), "B1")
    for case, folder in (("G107", "107.29+5.64"), ("S1", "109.871+2.114")):
        ids = [k for k, item in choices[0].items() if item.collection_key == (folder, "m_band", "CH3OH 6668")]
        if not ids:
            continue
        selection = reference.select(ids)
        checks.check("collection", selection == actual.select(ids), case)
        samples[case] = dict(datasets=len(ids), members=len(selection.members),
                             excluded=sum(d.excluded_count for d in selection.datasets),
                             ordered=key([(str(m.path), m.mjd_utc, m.sha256) for m in selection.members]))
    return entries, counts, samples, summaries


def compare(state, root, origin=None, *, image=None):
    """Compare every column and independently check ZIP consumer semantics and masks."""
    from .pilot import require_root

    start = monotonic()
    require_root(root)
    checks = Checks()
    with store.diagnostics(), ExitStack() as stack:
        path = image or store.location(state, root)
        index = state / "index.zip"
        require(store.files(path)[0], "DB_MISSING")
        require(store.private(index), "DB_ZIP_MISSING")
        stack.enter_context(live.refresh_lock(index))
        with live.publication_lock(root, index, readonly=True):
            initial = shadow.inputs(root, index, origin)
            stream = stack.enter_context(os.fdopen(os.open(index, os.O_RDONLY | os.O_NOFOLLOW), "rb"))
            db = stack.enter_context(store.connection(path))
            generation = schema.generation(db)["generation"]
            require(generation, "DB_NO_GENERATION")
        schema.integrity(db)
        try:
            zipped = stack.enter_context(ZipFile(stream))
            info = live.metadata(zipped, root)
            registry = published_registry(info)
            cache = json.loads(zipped.read("cache.json"))
            review = json.loads(zipped.read("review.json"))
            source, stamps, names = sidecars(root)
            checks.check("registry_policy", load_registry() == registry, "transitions")
            checks.check("flag_digests", info["auxiliary"]["flags"] ==
                         {r["path"]: r["sha256"] for r, _ in source.values()}, "flag_list")
            if checks.errors:
                return dict(status="mismatch", generation=generation, mismatches=checks.errors,
                            mismatch_count=sum(checks.errors.values()), examples=checks.examples,
                            hint="Refresh ZIP and rebuild the shadow on the same inputs.")
            bands = defaultdict(list)
            for name, item in cache.items():
                bands[str(live.band_folder(Path(name)))].append((name, item["stat"]))
            checks.check("inventory", info["inventory"] == {b: live.inventory_digest(v) for b, v in bands.items()},
                         "band")
            try:
                with shadow.directory(root) as fd:
                    live.verify_inputs(fd, cache, stamps)
            except ArchiveConfigError:
                checks.check("stale_zip", False, "refresh ZIP before comparing")
            for name, digest, spectrum, label, line, mjd, audit in db.execute("""
                    SELECT path,sha256,spectral_sha256,fits_object,line_id,mjd_utc,audit_json
                    FROM physical_file"""):
                item = cache.get(name)
                if item is None:
                    checks.check("inventory", False, key(name))
                    continue
                decoded = registry.classify(item["row"], name.split("/")[1])
                projected = dict(sha256=digest, spectral_sha256=spectrum, header={"OBJECT": label},
                                 identified_transition=line)
                if mjd is not None:
                    projected["mjd_utc"] = mjd
                if evidence(decoded) != evidence(projected):
                    checks.check("duplicate_and_replacement", False, key(name))
                if json.loads(audit)["evidence"] != item["audit"]:
                    checks.check("audit_cards", False, key(name))
            entries, counts, samples, summaries = catalogue(db, root, zipped, info, registry, names, checks)
            for row in review["files"]:
                name = row["path"]
                expected = registry.classify(cache[name]["row"], name.split("/")[1])
                checks.check("review", dict(row, reasons=expected["reasons"]) == expected, key(name))
            candidate = Candidate(stack, path.parent)
            with shadow.stable_inputs():
                project(candidate, root, index, registry, cache, entries, review, source, stamps, {}, initial,
                        summaries=summaries)
            del cache, entries
            values = shadow.metadata(initial.root_id, registry, candidate, molecule.policy(registry))
            checks.check("generation_evidence", shadow.head(db) == values, "generation")
            for table in TABLES:
                check_rows(db, candidate, table, checks)
            for kind, name, _, _ in schema.expected():
                if kind == "table" and name not in TABLES and name != "generation":
                    checks.check("unmanaged", not db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone(), name)
        except (BadZipFile, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise store.DatabaseError("DB_COMPARISON_INPUT") from exc
        with live.publication_lock(root, index, readonly=True):
            require(initial == shadow.inputs(root, index, origin), "DB_STALE")
        return dict(status="mismatch" if checks.errors else "equivalent", generation=generation,
                    mismatch_count=sum(checks.errors.values()), mismatches=checks.errors, examples=checks.examples,
                    rows=candidate.counts, files=candidate.status, selection=counts, samples=samples,
                    seconds=round(monotonic() - start, 6))
