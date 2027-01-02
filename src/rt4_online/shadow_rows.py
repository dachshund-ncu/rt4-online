"""Lossless RT4 projection for the offline shadow builder. No serving or access policy."""

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from . import archive_history as history, archive_pilot as reader, molecule
from .archive import validate_entry
from .archive_summaries import build_summaries, pack, unpack
from .archive_schema import DatabaseError
from .datasets import ViewerError
from .flags import flag_records
from .pilot import private_file

NAMESPACE = "ncu:rt4:metvar:v1"
# Parent first. No table here can convey authorization or approve a publication.
TABLES = ("registry", "observatory", "telescope", "band", "transition", "dataset", "dataset_summary",
          "flag_list", "flag_record", "dataset_flag", "observation", "product", "alias",
          "physical_file", "membership", "product_location", "finding")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def key(*parts):
    return sha256(encode(parts).encode("ascii")).hexdigest()


def require(condition, code="DB_SHADOW_INVALID"):
    if not condition:
        raise DatabaseError(code)


def row_hash(row):
    return sha256(encode(row).encode("ascii")).digest()


def table_hash(hashes):
    """Fixed-width row hashes form a multiset independent of SQL insertion order."""
    return sha256(b"".join(sorted(hashes))).hexdigest()


class Partitions:
    """Bind every projected column to its source directory, independent of insertion order."""

    def __init__(self):
        self.rows = defaultdict(lambda: defaultdict(list))

    def record(self, source, table, digest):
        self.rows[source][table].append(digest)

    def digests(self):
        return {source: key({t: table_hash(v) for t, v in rows.items()})
                for source, rows in self.rows.items()}


class Candidate:
    """Anonymous, private row streams. Keep JSON conversion and FITS work outside BEGIN."""

    incremental = False

    def __init__(self, stack=None, folder=None):
        self.streams = {t: stack.enter_context(TemporaryFile(dir=folder)) for t in TABLES} if stack else {}
        self.hashes = {t: [] for t in TABLES}
        self.parts = Partitions()
        self.source = ""
        self.unlocated = {}
        self.retained = {}
        self.findings = Counter()
        self.first = {}
        self.history = {}
        self.previous_history = {}
        self.history_decoded = 0
        self.history_issues = Counter()
        self.review_counts = defaultdict(Counter)
        self.counts = Counter()
        self.status = Counter()
        self.masks = {}
        self.readable = 0
        self.incomplete = set()

    def add(self, table, *row):
        line = (encode(row) + "\n").encode()
        self.streams[table].write(line)
        self.record(table, sha256(line[:-1]).digest())

    def record(self, table, digest):
        self.parts.record(self.source, table, digest)
        if not self.incremental:
            self.hashes[table].append(digest)
        self.counts[table] += 1

    def rows(self, table):
        stream = self.streams[table]
        stream.seek(0)
        return map(json.loads, stream)

    def finding(self, kind, reason, details, path=None, dataset=None):
        # A new earlier duplicate must not renumber the rest of the review queue.
        values = (path, dataset, kind, reason, encode(details))
        ordinal = self.findings[values]
        self.findings[values] += 1
        identifier = int(key(values, ordinal)[:15], 16)
        prior = self.source
        if path:
            self.source = path.partition("/")[0]
        else:
            self.unlocated[str(identifier)] = self.source
        self.add("finding", identifier, *values)
        self.source = prior
        if kind == "location":
            self.history_issues[reason] += 1

    def digest(self):
        return key(self.partitions(), self.history)

    def partitions(self):
        return self.retained | self.parts.digests()


def verified_previous(folder, record, scratch, inputs):
    """Check receipt, original bytes and independent SALSA metadata before linking IDs."""
    old = record["previous"]
    backup = folder / record["backup"]
    expected = inputs.versions.get(backup)
    try:
        actual = reader.fingerprint(backup.lstat())
    except FileNotFoundError:
        actual = None
    if actual != expected:
        raise reader.InputChanged
    if expected is None:
        return False
    private_file(backup)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        row = reader.read_observation(fd, Path(backup.name), scratch, strict=True, expected=expected)
    finally:
        os.close(fd)
    if row["reasons"] or any(row.get(k) != old[k] for k in ("sha256", "size_bytes", "mjd_utc")):
        return False
    if old.get("spectral_sha256") and old["spectral_sha256"] != row.get("spectral_sha256"):
        return False
    if "labels" in old and old["labels"] != [c[:3] for c in row["_audit"]["cards"] if c[1] == "MOLECULE"]:
        return False
    return all(old["header"].get(k) == row["header"].get(k) for k in ("OBJECT", "DATE-OBS", "FREQ"))


def versions(root, index, cache, out, inputs, scratch):
    """Only inherit a measurement through a complete verified chain of committed receipts."""
    chains = defaultdict(list)
    invalid = set()
    for tx in reversed(inputs.transactions):
        if tx.outcome != "committed":
            out.finding("location", tx.outcome, {"transaction": tx.transaction})
            if tx.outcome in ("invalid", "incomplete"):
                # An unreadable manifest can hide a predecessor of any destination.
                invalid.add(None)
            continue
        folder = history.replacement.history(index, root, tx.transaction)
        for record in tx.records:
            name = record["destination"]
            old = record["previous"]
            head = cache.get(name, {}).get("row", {})
            try:
                # A verification is reusable only for this exact receipt and pinned original.
                stamp = inputs.versions.get(folder / record["backup"])
                proof = key(tx.transaction, tx.evidence, record, stamp)
                if stamp is not None and proof in out.previous_history:
                    if reader.fingerprint((folder / record["backup"]).lstat()) != stamp:
                        raise reader.InputChanged
                    valid = out.previous_history[proof]
                else:
                    out.history_decoded += int(stamp is not None)
                    valid = verified_previous(folder, record, scratch, inputs)
                out.history[proof] = valid
                if (not valid
                        or tx.excluded.get(name) == "inconsistent version history"
                        or old["mjd_utc"] != head.get("mjd_utc")
                        or old["header"]["OBJECT"] != head.get("header", {}).get("OBJECT")):
                    invalid.add(name)
            except FileNotFoundError as exc:
                # A stable missing original was already accounted for at capture.
                raise reader.InputChanged from exc
            except (ValueError, PermissionError):
                invalid.add(name)
            chains[name].append((tx.transaction, record, tx.evidence[0][1]))
    for name in list(chains):
        chain = chains[name]
        if (None in invalid or name in invalid or
                cache.get(name, {}).get("row", {}).get("sha256") != chain[-1][1]["new"]["sha256"]):
            out.finding("location", "unverified_history", [tx for tx, _, _ in chains.pop(name)], name)
    return chains


def products(out, name, row, dataset, chain):
    header = row["header"]
    first = chain[0][1]["previous"] if chain else row
    provider = key(NAMESPACE, name, first["sha256"])
    obs = key("observation-v1", "RT4", provider)
    out.add("observation", obs, "RT4", provider, None, None, None, None,
            str(first["header"].get("DATE-OBS", header["DATE-OBS"])), "DATE-OBS", "UTC", None,
            None, None, row["mjd_utc"], "SALSA FitsSpectrum")
    previous = None
    for ordinal in range(len(chain) + 1):
        active = ordinal == len(chain)
        proof = {"reduction": "unknown", "calibration": "unknown"}
        if active:
            version = row
        else:
            tx, record, manifest = chain[ordinal]
            version = record["previous"]
            proof.update(transaction=tx, manifest_sha256=manifest, flagged_at_commit=record["flagged"],
                         previous=version)
        digest = version["sha256"]
        version_key = chain[ordinal - 1][0] if ordinal else "original"
        product = key("product-v1", obs, version_key, digest)
        hz = version["header"].get("FREQ")
        out.add("product", product, obs, version_key, digest, previous, None,
                float(hz) if reader.numeric(hz) else None, None, None, encode(proof))
        label = version["header"]["OBJECT"]
        out.add("alias", product, label, label.casefold(), 0)
        if dataset and active:
            out.add("product_location", product, dataset, name, None, None, None, None, "verified")
        elif not active and dataset and record["dataset"] == dataset:
            out.add("product_location", product, dataset, None, tx + "/" + record["id"], name,
                    version["mjd_utc"], Path(name).name, "verified")
        previous = product
    return previous


def flags(out, sidecars, stats):
    parsed = {}
    for folder, (record, raw) in sorted(sidecars.items()):
        name = record["path"]
        out.source = name.partition("/")[0]
        out.add("flag_list", name, record["sha256"], encode(stats[name]))
        try:
            records = list(flag_records(BytesIO(raw)))
        except ViewerError as exc:
            out.finding("flag", exc.code, record, name)
            parsed[folder] = None
        else:
            for n, label in enumerate(records):
                out.add("flag_record", name, n, label)
            parsed[folder] = set(records)
    return parsed


def project(out, root, index, registry, cache, entries, review, sidecars, flag_stats, times, inputs, *, summaries=None):
    if getattr(out, "unchanged", False):
        # Even cached originals must still be the files observed at capture.
        for path, stamp in inputs.versions.items():
            if reader.fingerprint(path.lstat()) != stamp:
                raise reader.InputChanged
        times["molecule"] = 0.0
        return
    out.add("registry", registry.digest, encode(registry.document()))
    out.add("observatory", "NCU", "Piwnice")
    out.add("telescope", "RT4", "NCU", "RT4")
    for band in sorted({rule.sub_cat for rule in registry.lines.values()}):
        out.add("band", band, band)
    for line, rule in sorted(registry.lines.items()):
        out.add("transition", line, rule.sub_cat, *map(float, rule.frequency_range), encode(rule.settings()))

    start = monotonic()
    lists = flags(out, sidecars, flag_stats)
    times["flag_records"] = monotonic() - start
    out.source = ""
    with TemporaryDirectory(dir=index.parent) as work:
        chains = versions(root, index, cache, out, inputs, Path(work) / "previous.fits")
    start = monotonic()
    if summaries is None:
        by_id = {entry["dataset_id"]: entry for entry in entries}
        summaries = build_summaries(by_id, by_id)
    times.setdefault("summaries", monotonic() - start)
    members = {}
    for entry in entries:
        validate_entry(entry, live=True)
        dataset = entry["dataset_id"]
        label, line = entry["object"], entry["transition"]
        require(dataset == reader.dataset_id(label, line))
        folder, band = entry["observations"][0]["path"].split("/")[:2]
        item = summaries[dataset]
        require(item.count == len(entry["observations"]), "DB_SUMMARY_INVALID")
        digest, values = pack(dataset, item)
        require(unpack((dataset, label, line, folder, band, digest, *values)) == item, "DB_SUMMARY_INVALID")
        out.source = folder
        out.add("dataset", dataset, NAMESPACE, label, line, folder, band, digest)
        out.add("dataset_summary", *values)
        if "flag_file" in entry:
            out.add("dataset_flag", dataset, entry["flag_file"]["path"])
        excluded = 0
        scope = lists[Path(entry["flag_file"]["path"]).parent] if "flag_file" in entry else set()
        require(scope is not None)
        for row in entry["observations"]:
            name = row["path"]
            excluded += Path(name).name in scope
            require(name not in members and name.split("/")[:2] == [folder, band])
            members[name] = dataset
            out.add("membership", dataset, name, row["mjd_utc"])
        require(excluded == entry.get("excluded_count", 0) == item.excluded_count, "DB_FLAG_MASK")
        out.masks[dataset] = excluded

    out.source = ""
    rejected = {row["path"]: row["reasons"] for row in review["files"]}
    withheld = set()
    for kind, field in (("skipped", "skipped"), ("flag", "flag_files")):
        for record in review[field]:
            # Ambiguous list reports name a group of paths within one
            # source, without designating any one of them as authoritative.
            folders = {p.partition("/")[0] for p in record.get("paths", ())}
            out.source = record.get("path", "").partition("/")[0]
            if not out.source and len(folders) == 1:
                out.source = folders.pop()
            out.review_counts[out.source]["skipped_entries" if kind == "skipped" else "flag_review_items"] += 1
            out.finding(kind, record["reason"], record, record.get("path"), record.get("dataset_id"))
    for field in ("multiple_labels", "multiple_locations"):
        for name, details in sorted(review[field].items()):
            out.source = name.partition("/")[0] if field == "multiple_labels" else details[0]
            out.finding("review", field, [name, details])
    known = out.first
    start = monotonic()
    reuse = out.audit_reuse(cache, registry, rejected, flag_stats) if out.incremental else None
    audit = molecule._rows(cache, entries, lists, review["skipped"], registry, reuse=reuse)
    elapsed = monotonic() - start
    evaluation = 0
    for name, item in cache.items():
        start = monotonic()
        result = next(audit)
        elapsed += monotonic() - start
        require(result["path"] == name)
        out.source = name.partition("/")[0]
        row = item["row"]
        out.readable += "mjd_utc" in row
        path = Path(name)
        header = row.get("header", {})
        start = monotonic()
        decision = registry.classify(row, path.parts[1])
        evaluation += monotonic() - start
        line = decision.get("identified_transition")
        dataset = members.get(name)
        if dataset:
            require(not decision["reasons"] and dataset == reader.dataset_id(header["OBJECT"], line))
            status = "accepted"
        else:
            status = "rejected" if name in rejected else "withheld"
            if status == "withheld" and (header["OBJECT"], line) not in withheld:
                withheld.add((header["OBJECT"], line))
                out.review_counts[out.source]["withheld_datasets"] += 1
            out.finding("review", status, rejected.get(name, []), name)
        out.status[status] += 1
        for reason in decision.get("warnings", ()):
            out.finding("warning", reason, {}, name, dataset)
        digest = row.get("sha256")
        if digest:
            if digest in known and known[digest] != name:
                out.finding("review", "identical_bytes", {"other": known[digest]}, name)
            known.setdefault(digest, name)
        else:
            out.incomplete.add(out.source)
        product = None
        if dataset or (name in chains and not row["reasons"]):
            product = products(out, name, row, dataset, chains.get(name, ()))
        require(not dataset or product)
        cards = {k: row[k] for k in ("primary", "header") if k in row}
        extra = {k: v for k, v in row.items() if k not in
                 ("primary", "header", "mjd_utc", "sha256", "size_bytes", "path", "spectral_sha256")}
        validation = dict(decoded=extra, status=status, reasons=decision["reasons"],
                          warnings=decision.get("warnings", []))
        diagnostic = {k: v for k, v in result.items() if k in
                      ("status", "reason", "block", "action", "transition", "transition_id", "proposed",
                       "rest_hz", "missing_hdus", "flagged")}
        hz = header.get("FREQ")
        out.add("physical_file", name, path.name, str(path.parent), *item["stat"], digest,
                row.get("spectral_sha256"), product, header.get("OBJECT"), row.get("mjd_utc"),
                float(hz) if reader.numeric(hz) else None, encode(cards),
                encode(dict(evidence=item["audit"], diagnosis=diagnostic)), encode(validation), line)
    for skipped in audit:
        out.finding("molecule", skipped["status"], skipped, skipped["path"])
    times["projection_registry"] = evaluation
    times["molecule"] = elapsed
    require(len(members) == out.status["accepted"] and out.status["rejected"] == len(rejected))
