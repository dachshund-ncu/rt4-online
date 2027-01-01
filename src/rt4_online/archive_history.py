"""Read existing replacement evidence without scanning, publishing or recovering the archive."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from fitsio import FITS

from . import archive_replacement as replacement
from .archive import SHA256, SOURCE, has_text, unique_fields, upload_file_limit
from .archive_import import inode, verify_staged
from .archive_live import fingerprint, publication_lock
from .archive_pilot import dataset_id
from .archive_write import directory
from .flags import FITS_NAME
from .maintenance_backup import HistoryProblem, history_head
from .transitions import valid_sub_cat

TX = re.compile("[0-9a-f]{32}")
INVALID = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError)
NORMALIZE = "normalize-molecule"
RESTORE = "restore-molecule"
REPLACE = "replace"


def require(condition):
    if not condition:
        raise ValueError("Invalid archive history record.")


def timestamp(value):
    instant = datetime.fromisoformat(value)
    require(instant.tzinfo is not None)
    return instant.astimezone(timezone.utc)


def safe_component(value):
    return isinstance(value, str) and value.isprintable() and "/" not in value and "\\" not in value


def display_metadata(value):
    """Redact terminal controls and apparent paths only in operator output."""
    # Keep separators inside labels (CepA/HW2) and between terms (Cep A / HW2).
    path = re.search(r"""(?:^|[\s=:'"(\[])(?:~|\.{1,2})?[/\\]\S""", value)
    if not value.isprintable() or value.startswith(("/", "\\")) or path:
        return "[redacted]"
    return value


def validate_product(row, operation):
    path = Path(row["destination"])
    require(len(path.parts) >= 3 and str(path) == row["destination"] and SOURCE.fullmatch(path.parts[0])
            and valid_sub_cat(path.parts[1]) and FITS_NAME.search(path.name)
            and all(safe_component(part) and part != ".." for part in path.parts))
    require(TX.fullmatch(row["id"]) and row["backup"] == row["id"] + ".fits")
    require(isinstance(row["flagged"], bool) and len(row["folder"]) == 2)
    if operation == REPLACE:
        require(safe_component(row["incoming"]) and FITS_NAME.search(row["incoming"]))
    else:
        require("incoming" not in row)
    source = row["previous"]["header"]["OBJECT"]
    transition = row["identified_transition"]
    # Match the writer's identity using the original labels, including any separators.
    require(has_text(source) and has_text(transition) and row["dataset"] == dataset_id(source, transition))
    for version in (row["previous"], row["new"]):
        require(version["header"]["OBJECT"] == source and SHA256.fullmatch(version["sha256"])
                and type(version["size_bytes"]) is int and version["size_bytes"] > 0)
        if operation == REPLACE:
            require("labels" not in version)
        else:
            require(version["labels"] and all(type(hdu) is int and hdu >= 0 and key == "MOLECULE" and isinstance(label, str)
                                              for hdu, key, label in version["labels"]))
            require([v for hdu, _, v in version["labels"] if hdu == 1] == [version["header"]["MOLECULE"]])
    require(row["previous"]["sha256"] != row["new"]["sha256"])
    require(type(row["previous"]["mjd_utc"]) in (int, float)
            and row["previous"]["mjd_utc"] == row["new"]["mjd_utc"])


@dataclass
class Transaction:
    transaction: str
    outcome: str
    operation: str = "unknown"
    utc: datetime | None = None
    records: list = field(default_factory=list)
    restore: str | None = None
    evidence: tuple = ()
    # Relative destination -> why this historical version cannot be restored.
    excluded: dict = field(default_factory=dict)

    def originals(self, root, index):
        require(self.operation == NORMALIZE and self.outcome == "committed")
        folder = replacement.history(index, root, self.transaction)
        return {r["destination"]: (folder / r["backup"], dict(r, superseded=r["destination"] in self.excluded))
                for r in self.records}

    def summary(self, matches):
        status = "unavailable"
        if self.outcome == "committed":
            if self.operation == NORMALIZE:
                reasons = {self.excluded.get(r["destination"]) for r in matches}
                if reasons == {"already restored"}:
                    status = "already restored"
                elif None in reasons:
                    status = "verify in preview"
            elif self.operation == REPLACE:
                status = "manual review only"
        return dict(transaction=self.transaction, operation=self.operation, outcome=self.outcome,
                    utc=self.utc.isoformat() if self.utc else None, restoration=status,
                    files=len(self.records), matched=len(matches),
                    destinations=[r["destination"] for r in matches],
                    sources=sorted({display_metadata(r["previous"]["header"]["OBJECT"]) for r in matches}))


def document(path):
    from .pilot import private_file

    private_file(path)
    before = fingerprint(path.lstat())
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(before == fingerprint(os.fstat(stream.fileno())))
        raw = stream.read()
    require(before == fingerprint(path.lstat()))
    return json.loads(raw, object_pairs_hook=unique_fields), (before, sha256(raw).hexdigest())


def read_transaction(root, index, tx):
    folder = replacement.history(index, root, tx)
    manifest, evidence = document(folder / "manifest.json")
    require(manifest["root"] == str(root) and manifest["transaction"] == tx)
    operation = manifest.get("operation", REPLACE)
    require(operation in (NORMALIZE, RESTORE, REPLACE))
    require(SHA256.fullmatch(manifest["transition_digest"]))
    if operation != REPLACE:
        require(TX.fullmatch(manifest["audit_id"]) and manifest["registry_digest"] == manifest["transition_digest"])
    restore = manifest.get("restore")
    require(TX.fullmatch(restore) if operation == RESTORE else restore is None)
    records = manifest["observations"]
    require(isinstance(records, list) and records)
    for row in records:
        validate_product(row, operation)
    require(len({r["destination"] for r in records}) == len({r["id"] for r in records}) == len(records))
    result = Transaction(tx, "incomplete", operation, timestamp(manifest["utc"]), records, restore)
    try:
        outcome, receipt = document(folder / "outcome.json")
    except FileNotFoundError:
        return result
    require(outcome["transaction"] == tx and outcome["outcome"] in ("committed", "rolled_back"))
    timestamp(outcome["utc"])
    result.outcome = outcome["outcome"]
    result.evidence = evidence, receipt
    return result


def discover(root, index):
    """Newest first. Never follow a versions symlink or use an untrusted name as a path."""
    base = index.with_name(index.name + ".versions")
    try:
        info = base.lstat()
    except FileNotFoundError:
        return []
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and not root.is_relative_to(base))
    result = []
    for path in base.iterdir():
        if not TX.fullmatch(path.name):
            continue
        try:
            result.append(read_transaction(root, index, path.name))
        except INVALID:
            result.append(Transaction(path.name, "invalid"))
    result.sort(key=lambda t: (t.utc or datetime.min.replace(tzinfo=timezone.utc), t.transaction), reverse=True)
    # A later write can reproduce exactly the same bytes. Validate lineage as
    # for a backup, then allow only the latest committed version per product.
    chains = {}
    for entry in result:
        if entry.outcome in ("committed", "rolled_back"):
            for row in entry.records:
                chains.setdefault(row["destination"], []).append((entry, row))
    for path, chain in chains.items():
        records = [(t.utc, row["previous"]["sha256"],
                    row["new" if t.outcome == "committed" else "previous"]["sha256"],
                    t.transaction, t.operation, t.restore, t.outcome) for t, row in chain]
        try:
            history_head(records)
        except HistoryProblem:
            for entry, _ in chain:
                entry.excluded[path] = "inconsistent version history"
            continue
        commits = [t for t, _ in chain if t.outcome == "committed"]
        restored = {t.restore for t in commits if t.operation == RESTORE}
        for entry in commits[1:]:
            entry.excluded[path] = "already restored" if entry.transaction in restored else "later transaction"
    return result


def matches(entry, product=None, source=None):
    return [r for r in entry.records
            if (not source or source.casefold() == r["previous"]["header"]["OBJECT"].casefold())
            and (not product or product.casefold() in r["destination"].casefold()
                 or product.casefold() in r.get("incoming", "").casefold())]


def labels(version):
    if "labels" in version:
        # Legacy values such as N/A are metadata, never filesystem components.
        return [[hdu, value] for hdu, _, value in version["labels"]]
    return [[hdu, cards["MOLECULE"]] for hdu, key in enumerate(("primary", "header"))
            if (cards := version.get(key, {})) and isinstance(cards.get("MOLECULE"), str)]


def check_file(root, folder, row, active, normalization):
    from .pilot import private_file

    dest = Path(row["destination"])
    old, new = row["previous"], row["new"]
    backup = folder / row["backup"]
    item = dict(destination=str(dest), source=old["header"]["OBJECT"], incoming=row.get("incoming"),
                flagged_at_commit=row["flagged"], previous_sha256=old["sha256"], new_sha256=new["sha256"],
                previous_labels=labels(old), new_labels=labels(new), backup=row["backup"],
                backup_verified=False, current_sha256=None, reasons=[])
    item["transition"] = row["identified_transition"]
    if old.get("spectral_sha256") and new.get("spectral_sha256"):
        item["spectral_match"] = old["spectral_sha256"] == new["spectral_sha256"]
    reasons = item["reasons"]
    evidence = None
    try:
        private_file(backup)
        before = fingerprint(backup.lstat())
        verify_staged(backup, old)
        if normalization:
            # The outcome retains no manifest checksum after the journal is cleared.
            # Verify the labels being offered against the retained original itself.
            with FITS(str(backup)) as hdus:
                original = [[i, card["value"]] for i, hdu in enumerate(hdus)
                            for card in hdu.read_header_list() if card["name"] == "MOLECULE"]
            require(original == item["previous_labels"])
        require(fingerprint(backup.lstat()) == before)
        item["backup_verified"] = True
        evidence = before
    except (*INVALID, RuntimeError):
        reasons.append("backup missing, unsafe, corrupt or inconsistent with recorded labels")
    try:
        with directory(root, dest.parent) as fd:
            require(inode(fd) == row["folder"])
            live, observed = replacement.current_digest(fd, dest.name)
        item["current_sha256"] = live
        if live != new["sha256"]:
            reasons.append("live FITS differs from the recorded version")
        elif normalization and (not active or active["block"] or active["sha256"] != live
                                or active["source"] != item["source"] or active["transition"] != item["transition"]
                                or active["stat"] != observed or active["dataset"] != row["dataset"]
                                or active["labels"] != item["new_labels"]):
            reasons.append("current MOLECULE report does not verify this version")
    except INVALID:
        reasons.append("destination missing, unsafe or inaccessible")
    # Only sanitize the presentation copy after checking the original values.
    for key in ("source", "transition"):
        item[key] = display_metadata(item[key])
    for key in ("previous_labels", "new_labels"):
        for pair in item[key]:
            pair[1] = display_metadata(pair[1])
    return item, evidence


@dataclass
class Review:
    details: dict
    evidence: tuple
    observations: tuple

    def recheck(self, root, index, values, report):
        """Called inside the normalizer's locks, before any scan or staging."""
        entries = discover(root, index)
        entry = next((t for t in entries if t.transaction == self.details["transaction"]), None)
        require(entry and entry.outcome == "committed" and entry.operation == NORMALIZE)
        require(self.observations and self == inspect_locked(root, index, values, entry, report, self.observations))
        return entry.originals(root, index)


def inspect_locked(root, index, values, entry, report, observations):
    from .molecule_write import permission
    from .pilot import running

    included = set(observations)
    details = entry.summary([r for r in entry.records if r["destination"] in included])
    details.update(products=[], eligible=0, restore=entry.restore, available=False)
    problems = []
    if entry.outcome == "rolled_back":
        problems.append("Publication rolled back. No restoration applies.")
    elif entry.outcome != "committed":
        problems.append("No verified commit. Preserve the journal and history for recovery.")
    elif entry.operation == REPLACE:
        problems.append("Full FITS replacement. Stop on any mismatch or later version. Copy the verified backup "
                        "to private scratch under its original name. Use Archive > Add observations > Inspect, "
                        "then confirm an eligible replacement separately.")
    elif entry.operation == RESTORE:
        problems.append("This records a restoration. It cannot be undone through history.")
    elif not report or not report["complete"]:
        problems.append("No complete current audit. Run molecule-report separately and review again.")
    else:
        try:
            record = running(index.parent)
            require(not record or record["root"] == str(root))
            permission(values, root, record)
        except (ValueError, OSError):
            problems.append("Check pilot upload and replacement permissions, account and archive access.")
    active = {r["path"]: r for r in report["products"]} if report else {}
    evidence = [entry.evidence, (report["manifest_digest"], report["verification"]) if report else None]
    folder = index.with_name(index.name + ".versions") / entry.transaction
    for row in entry.records:
        name = row["destination"]
        item, backup = check_file(root, folder, row, active.get(name), entry.operation == NORMALIZE)
        evidence.append(backup)
        if name not in included:
            item["reasons"].append("outside product or source filter")
        if name in entry.excluded:
            item["reasons"].append(entry.excluded[name])
        item["eligible"] = not problems and not item["reasons"]
        details["eligible"] += int(item["eligible"])
        details["products"].append(item)
    if not problems and len(observations) > upload_file_limit(values["RT4_ARCHIVE_MAX_UPLOAD_FILES"]):
        problems.append("Selection exceeds the configured batch limit.")
    if not problems and details["eligible"] != len(observations):
        problems.append("Some matching files failed verification. Review a narrower selection or investigate.")
    details["available"] = bool(observations) and not problems
    if details["restoration"] == "verify in preview":
        details["restoration"] = "available" if details["available"] else "unavailable"
    details["guidance"] = problems
    return Review(details, tuple(evidence), observations)


def preview(root, index, values, entry, selected):
    """Hold only the non-recovering publication lock. Never refresh or create lock files."""
    from .molecule_write import current

    with publication_lock(root, index, readonly=True):
        fresh = next((t for t in discover(root, index) if t.transaction == entry.transaction), None)
        require(fresh == entry)
        report = None
        if entry.operation == NORMALIZE and entry.outcome == "committed":
            try:
                report = current(index.parent, None, index)
            except INVALID:
                # A stale report must not prevent inspection of the retained versions.
                report = None
        return inspect_locked(root, index, values, entry, report, tuple(r["destination"] for r in selected))
