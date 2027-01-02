"""Reconcile a verified SQLite generation. Never write archive inputs or the ZIP."""

from collections import defaultdict
import json
from time import monotonic

from . import archive_db as store, archive_live as live, archive_shadow as shadow, archive_summaries as summaries
from .archive_sqlite import decoded
from .shadow_rows import Candidate, NAMESPACE, TABLES, encode, projection_hash, require, row_hash


def reusable(item, stamp):
    """Include stable rejected spectra. Require a completed byte read, even for rejection."""
    if item and item["stat"] == stamp and item["row"].get("sha256"):
        return item["row"]


class Delta(Candidate):
    """Retain hashes for verification, but stage only changed payloads for SQL."""

    incremental = True

    def __init__(self, path, original, token, initial, policy):
        super().__init__()
        self.before = {name: {} for name in TABLES}
        self.insert = defaultdict(list)
        self.update = defaultdict(list)
        self.keys = {}
        self.columns = {}
        self.cache = {}
        self.stamps = {}
        self.members = defaultdict(set)
        self.affected = set()
        self.recomputed = 0

        require(token, "DB_BUILD_REQUIRED")
        with store.connection(path) as db:
            store.unchanged(path, original)
            require(store.schema.generation(db)["generation"] == token, "DB_STALE")
            self.base = shadow.head(db)
            namespace, root, _, identification, spectral, decoder, provenance, validation = self.base
            require(namespace == NAMESPACE, "DB_POLICY")
            require(root == encode(initial.root_id), "DB_ROOT_CHANGED")
            evidence = json.loads(validation)
            require(evidence.get("format") == 2, "DB_BUILD_REQUIRED")
            previous = json.loads(provenance)
            self.invalidate = (decoder != shadow.DECODER or spectral != live.FULL_BAND or
                               any(previous.get(k) != policy[k] for k in ("application", "salsa")))
            # Re-evaluate the whole registry in scan. A YAML change alone need
            # not rebuild summaries when the line, members and flags still agree.
            self.reset_summaries = self.invalidate or identification != shadow.IDENTIFICATION_POLICY
            self.old = {r[0]: summaries.unpack(r) for r in db.execute(summaries.CATALOGUE)}
            self.flags = dict(db.execute("SELECT dataset_id,list_path FROM dataset_flag"))
            self.lists = dict(db.execute("SELECT path,fingerprint_json FROM flag_list"))
            for table in TABLES:
                columns = list(db.execute(f"PRAGMA table_info({table})"))
                self.columns[table] = [c[1] for c in columns]
                # Path is unique even when classification or the epoch changes.
                self.keys[table] = ((self.columns[table].index("path"),) if table == "membership"
                                    else tuple(c[0] for c in columns if c[5]))
                require(self.keys[table])
                for row in db.execute(f"SELECT * FROM {table}"):
                    self.before[table][self.identity(table, row)] = row_hash(row)
                    if table == "membership":
                        self.members[row[0]].add(row[1])
                    elif table == "physical_file":
                        self.remember(row)
        history = evidence["history"]
        require(projection_hash({t: rows.values() for t, rows in self.before.items()}, history)
                == evidence["digest"], "DB_INVALID_BASE")
        require(isinstance(history, dict) and all(type(value) is bool for value in history.values()),
                "DB_INVALID_BASE")
        self.proofs = history.keys()
        if not self.invalidate:
            self.previous_history = history

    def remember(self, row):
        name, _, _, dev, ino, size, mtime, ctime, sha, spectrum, _, _, mjd, _, cards, audit, validation, _ = row
        stamp = [dev, ino, size, mtime, ctime]
        self.stamps[name] = stamp
        if not self.invalidate and sha:
            self.cache[name] = dict(stat=stamp, row=decoded(name, mjd, size, sha, spectrum, cards, validation),
                                    audit=json.loads(audit)["evidence"])

    def identity(self, table, row):
        return tuple(row[i] for i in self.keys[table])

    def add(self, table, *row):
        old = self.before[table].pop(self.identity(table, row), None)
        digest = row_hash(row)
        if old is None:
            self.insert[table].append(row)
        elif old != digest:
            self.update[table].append(row)
        self.hashes[table].append(digest)
        self.counts[table] += 1

    def reconcile(self, cache, entries, flags, stats, times):
        self.cache.clear()
        stamps = {name: item["stat"] for name, item in cache.items()}
        require(all(item["row"].get("sha256") for item in cache.values()), "DB_UNREADABLE_FILE")
        require(not self.stamps or stamps, "DB_EMPTY_SCAN")
        require({stat[0] for stat in self.stamps.values()} <= {stat[0] for stat in stamps.values()},
                "DB_DEVICE_MISSING")
        stats.update(live.changes(stamps, self.stamps))
        stats["flag_changes"] = live.changes({k: encode(v) for k, v in flags.items()}, self.lists)
        return self.catalogue(entries, cache, flags, times)

    def catalogue(self, entries, cache, flags, times):
        """Compare complete membership after global qualification, including both list scopes."""
        start = monotonic()
        current = {entry["dataset_id"]: entry for entry in entries}
        self.affected = set(self.old) - current.keys()
        dirty = set()
        for key, entry in current.items():
            names = {r["path"] for r in entry["observations"]}
            side = entry.get("flag_file", {}).get("path")
            if (self.reset_summaries or key not in self.old or self.members[key] != names
                    or self.flags.get(key) != side or (side and self.lists[side] != encode(flags[side]))
                    or any(self.stamps.get(name) != cache[name]["stat"] for name in names)):
                dirty.add(key)
        self.affected.update(dirty)
        self.recomputed = len(dirty)
        times["dependencies"] = monotonic() - start
        start = monotonic()
        result = {k: self.old[k] for k in current.keys() - dirty}
        result.update(summaries.build_summaries(current, sorted(dirty)))
        times["summaries"] = monotonic() - start
        return result

    def changes(self):
        return {t: dict(inserted=len(self.insert[t]), updated=len(self.update[t]), deleted=len(self.before[t]))
                for t in TABLES}

    def apply(self, db):
        # A replacement can simultaneously change the active product, history
        # location and membership FK. Defer checking until the whole graph exists.
        db.execute("PRAGMA defer_foreign_keys=ON")
        db.execute("DELETE FROM generation")
        for table in reversed(TABLES):
            if self.before[table]:
                db.executemany(f"DELETE FROM {table} WHERE {self.predicate(table)}", self.before[table])
        for table in TABLES:
            if self.update[table]:
                fields = [i for i in range(len(self.columns[table])) if i not in self.keys[table]]
                if table == "product":
                    # The immutable identity trigger also fires for SET x=x.
                    identity = {"product_id", "obs_id", "version_key", "sha256"}
                    fields = [i for i in fields if self.columns[table][i] not in identity]
                sets = ",".join(self.columns[table][i] + "=?" for i in fields)
                db.executemany(f"UPDATE {table} SET {sets} WHERE {self.predicate(table)}",
                               (tuple(r[i] for i in fields) + self.identity(table, r) for r in self.update[table]))
            if self.insert[table]:
                args = ",".join("?" for _ in self.columns[table])
                db.executemany(f"INSERT INTO {table} VALUES ({args})", self.insert[table])

    def predicate(self, table):
        return " AND ".join(self.columns[table][i] + "=?" for i in self.keys[table])
