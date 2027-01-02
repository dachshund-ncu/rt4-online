"""Reconcile a verified SQLite generation. Never write archive inputs or the ZIP."""

from collections import Counter, defaultdict
import json
from time import monotonic

from . import archive_db as store, archive_live as live, archive_shadow as shadow, archive_summaries as summaries
from . import molecule, shadow_validation as validation
from .archive_sqlite import decoded
from .shadow_rows import Candidate, NAMESPACE, TABLES, Partitions, encode, require, row_hash


def reusable(item, stamp):
    """Include stable rejected spectra. Require a completed byte read, even for rejection."""
    if item and item["stat"] == stamp and item["row"].get("sha256"):
        return item["row"]


class Delta(Candidate):
    """Retain hashes for verification, but stage only changed payloads for SQL."""

    incremental = True

    def __init__(self, path, original, token, initial, policy):
        super().__init__()
        self.path = path
        self.before = {name: {} for name in TABLES}
        self.insert = defaultdict(list)
        self.update = defaultdict(list)
        self.keys = {}
        self.columns = {}
        self.cache = {}
        self.stamps = {}
        self.members = defaultdict(set)
        self.old = {}
        self.flags = {}
        self.lists = {}
        self.affected = set()
        self.recomputed = 0
        self.reasons = []
        self.remaining = Counter()
        self.kept = Counter()
        self.loaded = 0
        self.diagnoses = {}
        self.audit_reused = 0
        require(token, "DB_BUILD_REQUIRED")
        self.start_stamp = validation.stamp(path)
        with store.connection(path) as db:
            store.unchanged(path, original)
            require(store.schema.generation(db)["generation"] == token, "DB_STALE")
            self.base = shadow.head(db)
            namespace, root, _, identification, spectral, decoder, provenance, _ = self.base
            require(namespace == NAMESPACE, "DB_POLICY")
            require(root == encode(initial.root_id), "DB_ROOT_CHANGED")
            proof = self.proof = validation.evidence(self.base)
            self.full_check = not validation.matches(path, token, self.start_stamp)
            if self.full_check:
                store.verify_contents(db)
                validation.verify(db, proof)
            previous = json.loads(provenance)
            self.invalidate = (decoder != shadow.DECODER or spectral != live.FULL_BAND or
                               any(previous.get(k) != policy[k] for k in ("application", "salsa")))
            self.reset_summaries = self.invalidate or identification != shadow.IDENTIFICATION_POLICY
            self.proofs = proof["history"].keys()
            if not self.invalidate:
                self.previous_history = proof["history"]
            if self.invalidate:
                self.reasons.append("decoder_or_spectral_policy")
            if self.reset_summaries or previous != policy:
                self.reasons.append("registry_or_policy")
            if proof["versions"] != shadow.history_stamp(initial):
                self.reasons.append("history")
            old = proof["inventory"]
            require(set(proof["devices"]) <= set(initial.devices),
                    "DB_DEVICE_MISSING" if initial.devices else "DB_EMPTY_SCAN")
            changed = {d for d in old.keys() | initial.inventory.keys()
                       if old.get(d) != initial.inventory.get(d)}
            # A full build may include an unreadable path with no fingerprint
            # of its bytes. Force a retry even if its stat has not changed.
            changed.update(proof.get("incomplete", ()))
            self.scope = None if self.reasons else changed
            self.unchanged = self.scope == set()
            if self.unchanged:
                self.retained = proof["parts"]
                self.history = proof["history"]
                self.history_issues.update(proof.get("issues", {}))
                self.status.update(proof["files"])
                self.counts.update(proof["counts"])
                self.readable = proof["readable"]
                return
            if self.scope is not None:
                self.reasons.append("filesystem")
                # Receipts and unassigned list issues can affect another folder.
                if "" in proof["unlocated"].values():
                    self.scope = None
                    self.reasons.append("unscoped_review")
                elif initial.transactions:
                    self.scope.update(r["destination"].partition("/")[0]
                                      for tx in initial.transactions for r in tx.records)
                    self.reasons.append("history_destinations")
            for table in TABLES:
                columns = list(db.execute(f"PRAGMA table_info({table})"))
                self.columns[table] = [c[1] for c in columns]
                self.keys[table] = ((self.columns[table].index("path"),) if table == "membership"
                                    else tuple(c[0] for c in columns if c[5]))
                require(self.keys[table])
            self.remaining.update(proof["counts"])
            self.kept.update(proof["files"])
            self.readable = proof["readable"]
            self.load(db, self.scope)

    def includes(self, name):
        return self.scope is None or name.partition("/")[0] in self.scope

    def load(self, db, scope):
        """Read the rows reachable from these paths, including previous memberships."""
        datasets = {}
        for _, table, row in validation.records(db, scope, self.proof["unlocated"]):
            identity = self.identity(table, row)
            if identity in self.before[table]:  # static dictionary rows on later frontiers
                continue
            self.before[table][identity] = row_hash(row)
            self.remaining[table] -= 1
            if table == "physical_file":
                self.kept[self.remember(row)] -= 1
                self.readable -= row[12] is not None
                self.loaded += 1
            elif table == "dataset":
                datasets[row[0]] = (row[0], row[2], row[3], row[4], row[5], row[6])
            elif table == "dataset_summary":
                self.old[row[0]] = summaries.unpack((*datasets[row[0]], *row))
            elif table == "membership":
                self.members[row[0]].add(row[1])
            elif table == "flag_list":
                self.lists[row[0]] = row[2]
            elif table == "dataset_flag":
                self.flags[row[0]] = row[1]

    def duplicates(self, db, frontier, cache):
        """Other directories depend on the first path, not every copy of a digest."""
        digests = {item["row"].get("sha256") for item in frontier}
        digests.discard(None)
        prior, current = defaultdict(list), defaultdict(list)
        for digest, name in db.execute("SELECT sha256,path FROM physical_file "
                                       "WHERE sha256 IN (SELECT value FROM json_each(?))",
                                       (encode(list(digests)),)):
            prior[digest].append(name)
            if not self.includes(name):
                current[digest].append(name)
        for name, item in cache.items():
            digest = item["row"].get("sha256")
            if digest in digests:
                current[digest].append(name)
        for digest, names in current.items():
            first = min(names, key=lambda p: p.split("/"))
            self.first[digest] = first
            if first != min(prior[digest], key=lambda p: p.split("/"), default=None):
                yield from (p.partition("/")[0] for p in names)

    def expand(self, cache, skipped, issues, sidecars, unsafe, stats):
        """Close the old and new graph over exact OBJECT and first identical-byte evidence."""
        self.check_scan()
        if self.scope is None:
            return 0
        extra = 0
        if self.scope:
            with store.connection(self.path) as db:
                frontier = list(self.cache.values()) + list(cache.values())
                while frontier:
                    labels = {i["row"].get("header", {}).get("OBJECT") for i in frontier}
                    labels.discard(None)
                    related = {r[0].partition("/")[0] for r in db.execute(
                        "SELECT path FROM physical_file WHERE fits_object IN (SELECT value FROM json_each(?))",
                        (encode(list(labels)),))}
                    related.update(self.duplicates(db, frontier, cache))
                    related -= self.scope
                    if not related:
                        break
                    if "object_or_duplicate" not in self.reasons:
                        self.reasons.append("object_or_duplicate")
                    self.scope.update(related)
                    self.load(db, related)
                    frontier = []
                    for name, item in self.cache.items():
                        if name.partition("/")[0] in related:
                            cache[name] = item
                            frontier.append(item)
                            extra += 1
            if extra:
                ordered = sorted(cache.items(), key=lambda pair: pair[0].split("/"))
                cache.clear()
                cache.update(ordered)
        # Discovery and exact list reads covered the whole tree before filtering.
        for records in (skipped, issues):
            records[:] = [r for r in records if self.includes(r["path"])]
        for mapping in (sidecars, stats):
            for name in list(mapping):
                if not self.includes(str(name)):
                    del mapping[name]
        unsafe.difference_update([p for p in unsafe if not self.includes(str(p))])
        return extra

    def finish(self, stats):
        if not self.unchanged:
            self.counts += self.remaining
            self.status += self.kept
            if self.scope is not None:
                self.retained = {k: v for k, v in self.proof["parts"].items() if k and k not in self.scope}
                self.unlocated.update({k: v for k, v in self.proof["unlocated"].items()
                                       if v and v not in self.scope})
        if self.scope is not None:
            for folder, counts in self.proof.get("review", {}).items():
                if folder not in self.scope:
                    self.review_counts[folder] = counts
                    for name, count in counts.items():
                        stats[name] += count
        self.reclassified = stats["fits_files"]
        stats.update(fits_files=self.counts["physical_file"], reused=self.counts["physical_file"] - stats["scanned"],
                     datasets=self.counts["dataset"], candidate_files=self.counts["membership"],
                     review_files=self.status["rejected"])

    def verify(self, db):
        if self.unchanged:
            return
        parts = Partitions()
        for source, table, row in validation.records(db, self.scope, self.unlocated):
            parts.record(source, table, row_hash(row))
        require(parts.digests() == self.parts.digests(), "DB_INVALID_DELTA")
        # SQLite enforces all affected foreign keys before the deferred
        # transaction can commit. Independently validate the scientific joins.
        require(db.execute("PRAGMA foreign_keys").fetchone() == (1,), "DB_FOREIGN_KEYS")
        shadow.verify_members(db, self.masks, selected=True)

    def remember(self, row):
        name, _, _, dev, ino, size, mtime, ctime, sha, spectrum, _, _, mjd, _, cards, audit, validation, _ = row
        stamp = [dev, ino, size, mtime, ctime]
        self.stamps[name] = stamp
        if not self.invalidate and sha:
            info = json.loads(audit)
            validation = json.loads(validation)
            self.cache[name] = dict(stat=stamp, row=decoded(name, mjd, size, sha, spectrum, cards, validation),
                                    audit=info["evidence"])
            self.diagnoses[name] = (info["diagnosis"], validation["status"])
            return validation["status"]
        return json.loads(validation)["status"]

    def identity(self, table, row):
        return tuple(row[i] for i in self.keys[table])

    def add(self, table, *row):
        old = self.before[table].pop(self.identity(table, row), None)
        digest = row_hash(row)
        if old is None:
            self.insert[table].append(row)
        elif old != digest:
            self.update[table].append(row)
        self.record(table, digest)

    def reconcile(self, cache, entries, flags, stats, times):
        stamps = {name: item["stat"] for name, item in cache.items()}
        require(all(item["row"].get("sha256") for item in cache.values()), "DB_UNREADABLE_FILE")
        stats.update(live.changes(stamps, self.stamps))
        stats["flag_changes"] = live.changes({k: encode(v) for k, v in flags.items()}, self.lists)
        return self.catalogue(entries, cache, flags, times)

    def catalogue(self, entries, cache, flags, times):
        """Compare complete membership after global qualification, including both list scopes."""
        start = monotonic()
        current = {entry["dataset_id"]: entry for entry in entries}
        self.current_flags = {k: e.get("flag_file", {}).get("path") for k, e in current.items()}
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
        if dirty:
            result.update(summaries.build_summaries(current, sorted(dirty)))
        times["summaries"] = monotonic() - start
        return result

    def audit_reuse(self, cache, registry, rejected, flag_stats):
        """Keep a diagnosis only if every input to the MOLECULE decision still agrees."""
        if self.scope is None or self.lists != {k: encode(v) for k, v in flag_stats.items()}:
            return None
        prior = molecule.identities(self.cache, registry)
        member = {p: d for d, paths in self.members.items() for p in paths}

        def reuse(name, item, dataset, counts):
            if self.stamps.get(name) != item["stat"] or name not in self.diagnoses:
                return None
            if member.get(name) != dataset or (dataset and self.flags.get(dataset) != self.current_flags.get(dataset)):
                return None
            diagnosis, status = self.diagnoses[name]
            if (status == "rejected") != (name in rejected):
                return None
            row = item["row"]
            identity = (row.get("header", {}).get("OBJECT"), diagnosis["transition"], row.get("mjd_utc"))
            if (prior[identity] > 1) != (counts[identity] > 1):
                return None
            self.audit_reused += 1
            return diagnosis

        return reuse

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
