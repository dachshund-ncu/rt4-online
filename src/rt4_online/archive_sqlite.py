"""Selective B1 reads for offline comparison only. No fallback or write connection."""

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import groupby
import json
import os
from types import MappingProxyType

from . import archive_db as store, archive_live as live, archive_pilot as reader
from .archive import (ArchiveConfigError, approved_dataset, catalogue_sources,
                      collection_filters, select_archive, validate_entry)
from .archive_index import CataloguePage, FileEvidence, Generation, matches
from .archive_summaries import CATALOGUE, ORPHAN, Summary as Summary, unpack
from .archive_shadow import DECODER, NAMESPACE, require
from .transitions import load_registry, published_registry


HEAD = """SELECT g.token,g.published_utc,g.root_identity,g.archive_namespace,g.decoder_version,
                 g.spectral_policy,g.registry_digest,g.identification_policy,r.document_json
          FROM generation g JOIN registry r ON r.digest=g.registry_digest"""
HEADERS = """SELECT d.dataset_id,d.fits_object,d.line_id,d.directory,d.band_id,
                    f.path,f.sha256,f.fingerprint_json
             FROM dataset d LEFT JOIN dataset_flag l USING(dataset_id)
             LEFT JOIN flag_list f ON f.path=l.list_path"""
ORDER = " ORDER BY d.fits_object,d.line_id,d.dataset_id"
SEARCH = "SELECT d.dataset_id FROM dataset d"
IDS = " IN (SELECT value FROM json_each(?))"
MEMBERS = """SELECT m.dataset_id,m.path,m.mjd_utc,f.size_bytes,f.sha256,f.spectral_sha256,
                    f.cards_json,f.validation_json,
                    EXISTS (SELECT 1 FROM flag_record r
                            WHERE r.list_path=l.list_path AND r.basename=f.basename)
             FROM membership m JOIN physical_file f ON f.path=m.path
             LEFT JOIN dataset_flag l ON l.dataset_id=m.dataset_id
             WHERE m.dataset_id""" + IDS + " ORDER BY m.dataset_id,m.mjd_utc,m.path"
PHYSICAL = """SELECT path,dev,ino,size_bytes,mtime_ns,ctime_ns,sha256,spectral_sha256,
                     mjd_utc,cards_json,validation_json FROM physical_file"""
HISTORY = """SELECT l.dataset_id,p.obs_id,p.product_id,p.version_key,p.supersedes,
                    p.sha256,l.live_path,l.history_ref,l.status
             FROM product_location l JOIN product p USING(product_id)
             WHERE l.dataset_id""" + IDS + " ORDER BY l.dataset_id,p.obs_id,p.product_id"


def search_term(text, folder, label, line):
    return matches(text, folder, (label, line))


def decoded(name, mjd, size, digest, spectrum, cards, validation):
    if isinstance(validation, str):
        validation = json.loads(validation)
    row = dict(path=name, **json.loads(cards), **validation["decoded"])
    if digest is not None:
        row.update(sha256=digest, size_bytes=size)
    if spectrum is not None:
        row["spectral_sha256"] = spectrum
    if mjd is not None:
        row["mjd_utc"] = mjd
    return row


class SQLiteIndex:
    def __init__(self, state, root, enabled=None, *, enable_all=False):
        if not isinstance(enable_all, bool):
            raise ArchiveConfigError("ARCHIVE_ENABLE_ALL must be a boolean.")
        self.enabled = live.enabled_ids(enabled, enable_all)
        self.root = root
        self.path = store.location(state, root)
        self.registry = load_registry()
        self._catalogue = None

    def read(self):
        with store.diagnostics():
            original, _ = store.files(self.path)
            require(original, "DB_MISSING")
            with store.connection(self.path) as db:
                store.unchanged(self.path, original)
                head = db.execute(HEAD).fetchone()
                require(head and head[0], "DB_NO_GENERATION")
                token, utc, root_id, namespace, decoder, policy, digest, identification, document = head
                require(json.loads(root_id) == live.fingerprint(self.root.lstat())[:2], "DB_STALE")
                require((namespace, decoder, policy) == (NAMESPACE, DECODER, live.FULL_BAND), "DB_POLICY")
                registry = published_registry(dict(transitions=json.loads(document),
                                                   transition_digest=digest, identification_policy=identification))
                require(registry == self.registry, "DB_STALE")
        return SQLiteSnapshot(self, original, Generation(utc, token))


@dataclass(frozen=True)
class SQLiteSnapshot:
    index: SQLiteIndex
    original: os.stat_result
    generation: Generation

    @contextmanager
    def connection(self):
        with store.connection(self.index.path) as db:
            store.unchanged(self.index.path, self.original)
            require(db.execute("SELECT token FROM generation").fetchone() == (self.generation.stamp,), "DB_STALE")
            yield db

    def query(self, sql, parameters=()):
        with self.connection() as db:
            return db.execute(sql, parameters).fetchall()

    def _allowed(self, ids):
        enabled = self.index.enabled
        return (ids and len(set(ids)) == len(ids) and all(isinstance(k, str) and live.DATASET_ID.fullmatch(k)
                                                        for k in ids)
                and (enabled is None or set(ids).issubset(enabled)))

    def _datasets(self, keys, directory=None, band=None, line=None, text=None):
        """Apply instance restrictions before grouping, counting or reading members."""
        where, values = [], []
        if keys is not None:
            where.append("d.dataset_id" + IDS)
            values.append(json.dumps(keys))
        for column, value in (("directory", directory), ("band_id", band), ("line_id", line)):
            if value is not None:
                where.append("d." + column + "=?")
                values.append(value)
        if text is not None:
            where.append("rt4_matches(?,d.directory,d.fits_object,d.line_id)")
            values.append(text)
        clause = " WHERE " + " AND ".join(where) if where else ""
        return clause + ORDER, values

    def headers(self, ids=None):
        if ids is not None and not self._allowed(ids):
            return {}
        keys = self.index.enabled if ids is None else ids
        clause, values = self._datasets(keys)
        rows = {r[0]: r[1:] for r in self.query(HEADERS + clause, values)}
        return rows if keys is None else {key: rows[key] for key in keys if key in rows}

    def search(self, text="", *, directory=None, band=None, line=None):
        # The browser searches literal substrings. SQLite lower() is ASCII-only.
        keys = self.index.enabled
        clause, values = self._datasets(keys, directory, band, line, text)
        with self.connection() as db:
            db.create_function("rt4_matches", 4, search_term, deterministic=True)
            found = dict.fromkeys(row[0] for row in db.execute(SEARCH + clause, values))
        return tuple(found) if keys is None else tuple(key for key in keys if key in found)

    def _groups(self, headers):
        keys = list(headers)
        result = {}
        # Release the read transaction before classification or FITS admission.
        for start in range(0, len(keys), 32):
            rows = self.query(MEMBERS, (json.dumps(keys[start:start + 32]),))
            for key, group in groupby(rows, lambda r: r[0]):
                label, line, folder, band, path, digest, stamp = headers[key]
                require(reader.dataset_id(label, line) == key and self.index.registry.lines[line].sub_cat == band)
                observations, excluded = [], 0
                for _, name, mjd, size, sha, spectrum, cards, validation, flagged in group:
                    require(name.split("/", 2)[:2] == [folder, band])
                    row = decoded(name, mjd, size, sha, spectrum, cards, validation)
                    require(row["header"]["OBJECT"] == label)
                    observations.append(self.index.registry.classify(row, band))
                    excluded += flagged
                entry = reader.dataset(label, line, observations)
                if path is not None:
                    entry["flag_file"] = dict(path=path, sha256=digest, size_bytes=json.loads(stamp)[2])
                validate_entry(entry, live=True)
                require(all(not r["reasons"] for r in observations))
                result[key] = approved_dataset(self.index.root, entry, {}, excluded_count=excluded,
                                               registry=self.index.registry)
        require(len(result) == len(keys), "DB_INCOMPLETE")
        return {key: result[key] for key in keys}

    def catalogue(self):
        keys = self.index.enabled
        clause, args = self._datasets(keys)
        with self.connection() as db:
            orphan = ORPHAN + (" AND s.dataset_id" + IDS if keys is not None else "")
            require(not db.execute(orphan + " LIMIT 1", args).fetchone(), "DB_SUMMARY_ORPHAN")
            rows = db.execute(CATALOGUE + clause, args).fetchall()
        # Compare raw rows too. A warm cache must not mask damage within a generation.
        identity = (self.original.st_dev, self.original.st_ino, self.generation, rows)
        cached = self.index._catalogue
        if cached is not None and cached[0] == identity:
            choices = cached[1]
        else:
            items = {row[0]: unpack(row) for row in rows}
            if keys is not None:
                items = {key: items[key] for key in keys if key in items}
            choices = MappingProxyType(items)
            self.index._catalogue = identity, choices
        return CataloguePage(choices, catalogue_sources(choices), collection_filters(choices))

    def select(self, ids):
        headers = self.headers(ids)
        if not headers or len(headers) != len(ids) or len({h[1:4] for h in headers.values()}) != 1:
            return None
        return select_archive(self._groups(headers), ids)

    def history(self, ids):
        if not self._allowed(ids):
            return []
        return self.query(HISTORY, (json.dumps(ids),))


class SQLiteEvidence:
    """Operator-only WriteEvidence. Includes withheld and rejected rows, never exposed by the UI."""

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.registry = snapshot.index.registry
        self.flag_digests = dict(snapshot.query("SELECT path,sha256 FROM flag_list"))

    def _file(self, row):
        name, dev, ino, size, mtime, ctime, sha, spectrum, mjd, cards, validation = row
        decoded_row = decoded(name, mjd, size, sha, spectrum, cards, validation)
        return FileEvidence(name, [dev, ino, size, mtime, ctime],
                            self.registry.classify(decoded_row, name.split("/", 2)[1]))

    def files(self):
        # ZIP walks sorted directory components depth first. Plain path sorting
        # would put a.fits before a/child.fits, changing the first match.
        names = sorted((r[0] for r in self.snapshot.query("SELECT path FROM physical_file")),
                       key=lambda name: name.split("/"))
        for start in range(0, len(names), 1024):
            batch = names[start:start + 1024]
            rows = dict((r[0], r) for r in self.snapshot.query(
                PHYSICAL + " WHERE path" + IDS, (json.dumps(batch),)))
            for name in batch:
                yield self._file(rows[name])

    def find(self, kind, value):
        predicates = {"destination": "path=?", "file": "sha256=?", "spectrum": "spectral_sha256=?",
                      "time": "fits_object=? AND line_id=? AND mjd_utc=?"}
        rows = self.snapshot.query(PHYSICAL + " WHERE " + predicates[kind],
                                   value if kind == "time" else (value,))
        return [self._file(row) for row in sorted(rows, key=lambda row: row[0].split("/"))]

    def review(self, kind, path):
        return self.snapshot.query("SELECT reason,details_json FROM finding WHERE kind=? AND path=? ORDER BY finding_id",
                                   (kind, path))
