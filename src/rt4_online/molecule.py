"""Private, generation-bound MOLECULE diagnostics. No RAW rest correction."""

from collections import Counter
from contextlib import nullcontext
import csv
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from ncu_salsa_rt4.transitions import load_transition_registry

from .archive_live import fingerprint, publication_lock
from .archive_pilot import REST_KEYS, REST_TOLERANCE_HZ, numeric
from .archive_replacement import sync_directory, write_record
from .flags import FITS_NAME
from .transitions import IDENTIFICATION_POLICY, load_registry, registry_path


SCHEMA = "rt4-molecule-2"
REFERENCE = load_transition_registry()
UNITS = re.compile(r"\b([a-z]*hz|[a-z]*hertz|ghz|mhz|khz|m/s|km/s)\b", re.I)


def policy(registry):
    return dict(
        schema=SCHEMA,
        application=version("rt4-online"),
        salsa=version("ncu-salsa-rt4"),
        salsa_registry=REFERENCE.registry_version,
        salsa_digest=REFERENCE.digest,
        registry_version=IDENTIFICATION_POLICY,
        registry_digest=registry.digest,
        yaml_sha256=sha256(registry_path().read_bytes()).hexdigest(),
    )


def tokens(text):
    return re.sub(r"[\s_()-]+", "", text.casefold())


@lru_cache(maxsize=1024)
def label_status(label, line):
    if not label:
        return "MISSING"
    if label == line.fits_label:
        return "MATCH"
    key = tokens(label)
    if key == tokens(line.fits_label):
        return "COSMETIC"
    # Resolve historical shorthand only for comparison, never for identification.
    names = {
        t
        for t in REFERENCE.transitions
        if key in {tokens(a) for a in (t.fits_label, *t.aliases)}
        or any(
            key == tokens(prefix) + str(t.rest_frequency_hz // 1000000)
            for prefix in (t.molecule, t.fits_label.split()[0])
        )
    }
    # Some product names round to tenths of GHz. Never use these
    # comparisons to choose a transition or extrapolate a REST window.
    for t in REFERENCE.transitions:
        prefix = tokens(t.fits_label.split()[0])
        if key in {prefix + f"{t.rest_frequency_hz / 1e9:.1f}ghz", tokens(t.fits_label) + "mhz"}:
            names.add(t)
    if names == {line} or (
        key == tokens(line.molecule) and sum(t.molecule == line.molecule for t in REFERENCE.transitions) == 1
    ):
        return "ALIAS"
    if names or any(
        key.startswith(tokens(t.fits_label.split()[0])) and t.molecule != line.molecule
        for t in REFERENCE.transitions
    ):
        return "OTHER_TRANSITION"
    return "MISMATCH"


def diagnose(cards, registry, band):
    """Use the archive windows, then require agreement with SALSA identification."""
    rest, labels, invalid, repeated = {}, {}, False, False
    for i, key, value, comment in cards:
        if key in REST_KEYS:
            slot = (i, key)
            invalid |= (
                slot in rest
                or not numeric(value)
                or value <= 0
                or any(unit.lower() not in ("hz", "hertz") for unit in UNITS.findall(comment))
            )
            rest[slot] = value
        elif key in ("FREQUNIT", "RESTUNIT", "FREQ1UNI", "FREQ2UNI"):
            invalid |= str(value).strip().lower() not in ("hz", "hertz")
        elif key == "MOLECULE":
            repeated |= i in labels or not isinstance(value, str)
            labels[i] = value
    # The writer always targets HDU 1 and every existing MOLECULE card.
    # An absent optional card is not a missing mandatory declaration.
    missing_hdus = sorted(i for i in labels.keys() | {1} if not str(labels.get(i, "")).strip())
    hz = rest.get((1, "FREQ"))
    effective = rest.get((1, "RESTFRQ"), rest.get((0, "RESTFRQ"))) if hz is None else hz

    def issue(status, why):
        return dict(
            status=status,
            missing_hdus=missing_hdus,
            reason=why,
            block=why,
            rest_hz=effective,
            transition=None,
            proposed=None,
            transition_id=None,
        )

    if invalid:
        return issue("REST_INVALID", "Invalid or repeated REST card or non-Hz unit")
    if effective is None:
        return issue("REST_MISSING", "Missing HDU 1 FREQ and RESTFRQ")
    if any(abs(v - effective) > REST_TOLERANCE_HZ for v in rest.values()):
        return issue("REST_CONFLICT", "Effective REST declarations disagree")
    if any(((i, "FREQ1") in rest) != ((i, "FREQ2") in rest) for i in {k[0] for k in rest}):
        return issue("REST_CONFLICT", "Incomplete polarization pair")
    header = {k: v for (i, k), v in rest.items() if i == 1}
    decision = registry.resolve(dict(header, FREQ=effective), band)
    if not decision.transition:
        status = (
            "AMBIGUOUS" if sum(t.matches(effective) for t in registry.lines.values()) > 1 else "UNKNOWN_TRANSITION"
        )
        reference = REFERENCE.identify(effective).transition
        note = f" SALSA identifies {reference.fits_label}." if reference else ""
        return issue(status, " ".join(decision.issues) + note)
    line = REFERENCE.identify(effective).transition
    if not line or line.fits_label != decision.transition:
        return issue(
            "REGISTRY_CONFLICT", f"Archive {decision.transition}, SALSA {line.fits_label if line else 'unknown'}"
        )
    block = " ".join(decision.issues)
    if hz is None:
        return dict(
            issue("REST_MISSING", "HDU 1 FREQ required"),
            transition=decision.transition,
            transition_id=line.id,
            proposed=line.fits_label,
        )
    present = {v for v in labels.values() if isinstance(v, str) and v.strip()}
    if repeated or len(present) > 1:
        status = "LABEL_CONFLICT"
        block = "Conflicting or repeated MOLECULE"
    else:
        status = label_status(next(iter(present), ""), line)
        if missing_hdus and status != "OTHER_TRANSITION":
            status = "MISSING"
    return dict(
        status=status,
        missing_hdus=missing_hdus,
        rest_hz=effective,
        transition=decision.transition,
        transition_id=line.id,
        proposed=line.fits_label,
        block=block,
        reason={
            "MATCH": "Canonical",
            "MISSING": "Absent or blank label",
            "COSMETIC": "Formatting only",
            "ALIAS": "Unique historical shorthand",
            "MISMATCH": "Unrecognized spelling or incomplete label",
            "OTHER_TRANSITION": "Label suggests another line or species",
            "LABEL_CONFLICT": "Inconsistent labels",
        }[status],
    )


def rows(cache, entries, flags, skipped, registry, **_):
    members = {r["path"]: e["dataset_id"] for e in entries for r in e["observations"]}
    identities = Counter()
    for name, item in cache.items():
        row = item["row"]
        header = row.get("header", {})
        if "mjd_utc" in row:
            identities[header.get("OBJECT"), registry.resolve(header).transition, row["mjd_utc"]] += 1
    for name, item in cache.items():
        row, evidence = item["row"], item["audit"] or {}
        cards = evidence.get("cards", [])
        header = row.get("header", {})
        path = Path(name)
        band = path.parts[1]
        decision = diagnose(cards, registry, band)
        reasons = row["reasons"]
        label_failure = decision["status"] in ("MISSING", "OTHER_TRANSITION", "LABEL_CONFLICT") and (
            reasons and all("MOLECULE" in reason for reason in reasons)
        )
        if (
            not evidence
            or not cards
            or any("Expected a primary" in r for r in reasons)
            or ("mjd_utc" not in row and not label_failure and not decision["status"].startswith("REST_"))
        ):
            decision.update(status="READ_ERROR", block="FITS validation failed", reason=" ".join(reasons))
        source = header.get("OBJECT")
        key = source, decision["transition"], row.get("mjd_utc")
        block = decision["block"]
        if not block and name not in members:
            block = "Not published in the live archive"
        if not block and identities[key] > 1:
            block = "Ambiguous archive identity"
        if evidence.get("compressed"):
            block = "Compressed container"
        scope = flags.get(Path(*path.parts[:2]), flags.get(path.parent, ()))
        if scope is None:
            block = "Invalid flag list"
        if decision["status"] == "MATCH":
            action = "none"
        elif block:
            action = "blocked"
        elif decision["status"] == "OTHER_TRANSITION":
            action = "confirm"
        else:
            action = "eligible"
        metadata = {k: v for _, k, v, _ in cards}
        yield dict(
            path=name,
            observation_id=sha256(name.encode()).hexdigest(),
            dataset=members.get(name),
            source=source,
            band=band,
            utc=header.get("DATE-OBS"),
            mjd=row.get("mjd_utc", header.get("MJD-OBS")),
            reducer=metadata.get("SOFTWARE", metadata.get("CREATOR")),
            release=metadata.get("VERSION"),
            flagged=path.name in scope if scope is not None else None,
            sha256=row.get("sha256"),
            stat=item["stat"],
            cards=cards,
            labels=[[i, v] for i, k, v, c in cards if k == "MOLECULE"],
            rest_unit="Hz",
            action=action,
            validation=reasons,
            **dict(decision, block=block),
        )
    for skip in skipped:
        if FITS_NAME.search(skip["path"]):
            yield dict(
                path=skip["path"],
                status="READ_ERROR",
                block=skip["reason"],
                reason=skip["reason"],
                action="blocked",
            )


def cell(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def invalidate(state):
    pointer = state / "molecule-current.json"
    if pointer.exists():
        from .pilot import private_file

        private_file(pointer)
        name = json.loads(pointer.read_bytes())["id"]
        pointer.unlink()
        if re.fullmatch("[0-9a-f]{32}", name):
            previous = state / ("molecule-" + name)
            if previous.is_dir() and not previous.is_symlink():
                for filename in ("manifest.json", "report.csv", "summary.txt", "stats.json"):
                    (previous / filename).unlink(missing_ok=True)
                if not any(previous.iterdir()):
                    previous.rmdir()


def publish_report(root, index, snapshot, stats, *, parent_fd=None):
    started = monotonic()
    state = index.parent
    uid = uuid4().hex
    target = state / ("molecule-" + uid)
    registry = snapshot["registry"]
    generation = snapshot["generation"]
    counts = {key: Counter() for key in ("status", "action", "source", "band", "transition")}
    active = policy(registry)
    meta = dict(
        active,
        id=uid,
        generation=generation,
        utc=datetime.now(timezone.utc).isoformat(),
        scan=stats,
        skipped=snapshot["skipped"],
    )
    with TemporaryDirectory(dir=state) as temp:
        folder = Path(temp)
        with (
            (folder / "manifest.json").open("w") as out,
            (folder / "report.csv").open("w", newline="", encoding="utf-8", errors="backslashreplace") as table,
        ):
            out.write(json.dumps(meta)[:-1] + ',"products":[')
            writer = csv.DictWriter(
                table,
                (
                    "path",
                    "observation_id",
                    "dataset",
                    "source",
                    "band",
                    "utc",
                    "mjd",
                    "reducer",
                    "release",
                    "flagged",
                    "labels",
                    "missing_hdus",
                    "rest_hz",
                    "rest_unit",
                    "transition",
                    "transition_id",
                    "proposed",
                    "status",
                    "reason",
                    "action",
                    "block",
                    "validation",
                    "sha256",
                    "stat",
                    "cards",
                ),
                quoting=csv.QUOTE_ALL,
            )
            writer.writeheader()
            for number, record in enumerate(rows(**snapshot)):
                if number:
                    out.write(",")
                out.write(json.dumps(record, separators=(",", ":"), allow_nan=False))
                writer.writerow({k: cell(v) for k, v in record.items()})
                for k, counter in counts.items():
                    counter[str(record.get(k) or "-")] += 1
            complete = not (snapshot["skipped"] or counts["status"]["READ_ERROR"])
            for name in ("eligible", "confirm", "blocked", "none"):
                counts["action"].setdefault(name, 0)
            out.write('],"complete":' + json.dumps(complete) + ',"counts":' + json.dumps(counts) + "}")
            for stream in (out, table):
                stream.flush()
                os.fsync(stream.fileno())
        summary = (
            f"MOLECULE metadata audit: {counts['status'].total()} FITS, complete={complete}, "
            f"skipped={len(snapshot['skipped'])}\n{dict(counts['status'])}\n{dict(counts['action'])}\n"
            f"Report: {target}/report.csv\nManifest: {target}/manifest.json"
        )
        with (folder / "summary.txt").open("w") as stream:
            stream.write(summary + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        write_record(folder, "stats.json", counts)
        with (folder / "manifest.json").open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        sync_directory(folder)
        # Normalization already owns the publication lock while validating its plan.
        guard = (
            nullcontext(parent_fd)
            if parent_fd is not None
            else publication_lock(root, index, wait=True, readonly=True)
        )
        with guard as parent:
            if fingerprint(index.lstat()) != generation or policy(load_registry()) != active:
                raise ValueError("Generation changed during MOLECULE audit")
            os.rename(folder, target)
            os.fsync(parent)
            write_record(state, "molecule-current.json", dict(id=uid, sha256=digest))
    return summary, monotonic() - started
