"""Local operator only. Stage header-only edits and commit through archive replacement."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import pwd
import re
import sys
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from astropy.io import fits
from fitsio import FITS

from . import archive_replacement as replacement
from .archive import upload_file_limit
from .archive_import import inode, verify_staged
from .archive_live import fingerprint, publication_lock, refresh_lock, refresh_locked
from .archive_matching import replaceable_file, stale
from .archive_pilot import read_observation
from .archive_write import directory
from .molecule import artifact_hashes, diagnose, invalidate, policy, publish_report, rows
from .transitions import IDENTIFICATION_POLICY, load_registry, registry_path


def inspect(path):
    """Independent reader. Include data padding and exact non-target header images."""
    result = []
    with (
        fits.open(path, memmap=False, do_not_scale_image_data=True, disable_image_compression=True) as hdus,
        path.open("rb") as stream,
    ):
        hdus.verify("exception")
        for hdu in hdus:
            if ("CHECKSUM" in hdu.header and hdu.verify_checksum() != 1) or (
                "DATASUM" in hdu.header and hdu.verify_datasum() != 1
            ):
                raise ValueError("Invalid FITS checksum")
            info = hdu.fileinfo()
            stream.seek(info["datLoc"])
            remaining = info["datSpan"]
            digest = sha256()
            while remaining:
                chunk = stream.read(min(remaining, 262144))
                if not chunk:
                    raise ValueError("Truncated FITS")
                digest.update(chunk)
                remaining -= len(chunk)
            cards = [c.image for c in hdu.header.cards if c.keyword not in ("MOLECULE", "CHECKSUM", "DATASUM")]
            result.append((cards, digest.digest(), hdu.header.get("MOLECULE")))
        if stream.read(1):
            raise ValueError("Unexpected trailing FITS data")
    return result


def patch(original, target, label, restore=None):
    before = inspect(original)
    if restore:
        verify_staged(*restore)
        copyfile(restore[0], target)
    else:
        copyfile(original, target)
        with FITS(str(target), "rw") as hdus:
            for i, hdu in enumerate(hdus):
                header = hdu.read_header()
                if i == 1 or "MOLECULE" in header:
                    hdu.write_key(
                        "MOLECULE", label, header.get_comment("MOLECULE") if "MOLECULE" in header else ""
                    )
                    if "CHECKSUM" in header:
                        hdu.write_checksum()
    after = inspect(target)
    for i, (old, new) in enumerate(zip(before, after, strict=True)):
        if old[:2] != new[:2] or (not restore and new[2] != (label if i == 1 or old[2] is not None else None)):
            raise ValueError("Header or binary integrity check failed")
    if restore:
        verify_staged(target, restore[1])


def current(state, path, index, *, automatic=False):
    from .pilot import private_file

    pointer = state / "molecule-current.json"
    if automatic and not os.path.lexists(pointer):
        return None
    private_file(pointer)
    stamp = json.loads(pointer.read_bytes())
    if not re.fullmatch("[0-9a-f]{32}", stamp["id"]) or not re.fullmatch("[0-9a-f]{64}", stamp["sha256"]):
        raise ValueError("Invalid MOLECULE pointer. Check private state and run molecule-report.")
    expected = state / ("molecule-" + stamp["id"]) / "manifest.json"
    if (path and path.absolute() != expected) or expected.resolve() != expected:
        raise ValueError("Use the current private manifest")
    if automatic and not os.path.lexists(expected):
        return None
    private_file(expected)
    raw = expected.read_bytes()
    if sha256(raw).hexdigest() != stamp["sha256"]:
        raise ValueError("Modified MOLECULE manifest. Investigate private state before running molecule-report.")
    if "artifacts" in stamp and artifact_hashes(expected.parent) != stamp["artifacts"]:
        raise ValueError("Modified MOLECULE report. Investigate private state before running molecule-report.")
    report = json.loads(raw)
    if report["id"] != stamp["id"]:
        raise ValueError("MOLECULE report ID mismatch")
    if automatic and not report["complete"]:
        raise ValueError("Incomplete audit. Resolve skipped entries and read errors, then run molecule-report.")
    if (
        not index.exists()
        or report["generation"] != fingerprint(index.lstat())
        or not policy(load_registry()).items() <= report.items()
    ):
        if automatic:
            return None
        stale()
    report["manifest_digest"] = stamp["sha256"]
    report["verification"] = stamp.get("verification")
    return report


def permission(values, root, record):
    if (
        values["RT4_ARCHIVE_ALLOW_UPLOADS"] != "1"
        or values["RT4_ARCHIVE_ALLOW_REPLACEMENTS"] != "1"
        or record
        and not {"--allow-uploads", "--allow-replacements", "--archive-enable-all"} <= set(record["argv"])
    ):
        raise ValueError(
            "Missing permissions. Set RT4_ARCHIVE_ALLOW_UPLOADS=1 and RT4_ARCHIVE_ALLOW_REPLACEMENTS=1 in archive.conf and restart any running pilot with those permissions."
        )
    if not root.stat().st_mode & 0o222 or not os.access(root, os.W_OK):
        raise ValueError("Check archive directory write permissions for the pilot account.")
    if not hasattr(os, "O_TMPFILE") or not Path("/proc/self/fd").is_dir():
        raise ValueError("Replacement requires Linux O_TMPFILE and /proc/self/fd.")


def originals(index, root, transaction):
    from .archive_history import NORMALIZE, discover

    entry = next((t for t in discover(root, index) if t.transaction == transaction), None)
    if not entry or entry.operation != NORMALIZE or entry.outcome != "committed":
        raise ValueError("Expected a committed normalization for this archive")
    return entry.originals(root, index)


def selection(options, products, backups, *, display=None):
    fields = ("source", "band", "transition", "status", "observation")
    filters = {
        ("observation_id" if k == "observation" else k): set(getattr(options, k))
        for k in fields
        if getattr(options, k)
    }
    if options.acknowledge_conflict and (
        options.restore or not (options.observation or options.status == ["OTHER_TRANSITION"])
    ):
        raise ValueError("Specify --observation or --status OTHER_TRANSITION to acknowledge a conflict")
    selected = []
    other = 0
    counts = Counter()
    changes = Counter()
    for r in products:
        if any(r.get(k) not in choices for k, choices in filters.items()):
            continue
        other += r["status"] == "OTHER_TRANSITION"
        if options.restore:
            if r["path"] not in backups:
                continue
            version = backups[r["path"]][1]
            if r["block"] or version["superseded"] or r["sha256"] != version["new"]["sha256"]:
                stale()
        elif not (r["action"] == "eligible" or r["action"] == "confirm" and options.acknowledge_conflict):
            counts[r["action"]] += 1
            continue
        selected.append(r)
        labels = sorted({str(value) for _, value in r["labels"]})
        before = " | ".join(labels) or "(missing)"
        after = r["proposed"]
        if options.restore:
            previous = backups[r["path"]][1]["previous"]["labels"]
            after = " | ".join(sorted({str(card[2]) for card in previous})) or "(missing)"
        changes[before, after] += 1
    if display:
        root, index, report = display
        print("\nMOLECULE normalization" if not options.restore else f"MOLECULE restore {options.restore}")
        print(f"Archive: {root}\nManifest: {report['id']}\nGenerated: {report['utc']}")
        print("Filters:", ", ".join(f"{key}={sorted(v)!r}" for key, v in filters.items()) or "all")
        print(
            f"Selected FITS: {len(selected)}\nBlocked FITS: {counts['blocked']}\nSkipped conflicts: {counts['confirm']}"
        )
        if other:
            print(f"OTHER_TRANSITION in selection (including blocked): {other}")
        if counts["confirm"]:
            print(
                "OTHER_TRANSITION requires separate approval. Example for ALL conflicts. Keep any scope filters:\n"
                "./start_archive.sh normalize-molecule --apply --status OTHER_TRANSITION --acknowledge-conflict"
            )
        if selected:
            print("Planned changes:")
            for (before, after), n in sorted(changes.items()):
                print(f"  {before!r} -> {after!r}    {n}")
            print(f"Original FITS will be backed up.\nBackup directory: {index}.versions")
        else:
            print(f"No changes. No eligible products for this selection. Already canonical: {counts['none']}")
    return selected


def prepare(root, versions, scratch, r, registry, backup, *, acknowledge_conflict=False):
    path = Path(r["path"])
    key = uuid4().hex
    original = versions / (key + ".fits")
    with directory(root, path.parent) as fd:
        info = replaceable_file(fd, path.name)
        folder = inode(fd)
        if fingerprint(info) != r["stat"]:
            stale()
        old = read_observation(fd, path, original, strict=True)
        if (
            old.get("sha256") != r["sha256"]
            or "spectral_sha256" not in old
            or fingerprint(replaceable_file(fd, path.name)) != r["stat"]
        ):
            stale()
    with original.open("rb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        os.fsync(stream.fileno())
    verify_staged(original, old)
    decision = diagnose(old["_audit"]["cards"], registry, r["band"])
    if decision["status"] == "OTHER_TRANSITION" and not acknowledge_conflict:
        raise ValueError("Explicit acknowledgment required for conflicting MOLECULE")
    if decision["block"] or any(decision[k] != r[k] for k in ("status", "transition", "proposed", "missing_hdus")):
        stale()
    target = scratch / (key + ".fits")
    restore = (backup[0], backup[1]["previous"]) if backup else None
    patch(original, target, decision["proposed"], restore)
    fd = os.open(scratch, os.O_RDONLY | os.O_DIRECTORY)
    try:
        new = read_observation(fd, Path(target.name), scratch / "verify.fits", strict=True)
    finally:
        os.close(fd)
    if (
        new["reasons"]
        or new["spectral_sha256"] != old["spectral_sha256"]
        or new["mjd_utc"] != old["mjd_utc"]
        or new["sha256"] == old["sha256"]
    ):
        raise ValueError("Independent SALSA validation failed")

    def evidence(row):
        return dict(
            replacement.scientific(row, row),
            sha256=row["sha256"],
            size_bytes=row["size_bytes"],
            labels=[c[:3] for c in row["_audit"]["cards"] if c[1] == "MOLECULE"],
        )

    return dict(
        id=key,
        dataset=r["dataset"],
        destination=str(path),
        folder=folder,
        mode=info.st_mode & 0o777,
        stat=r["stat"],
        flagged=r["flagged"],
        identified_transition=r["transition"],
        backup=original.name,
        previous=evidence(old),
        new=evidence(new),
        reason=r["reason"],
    )


def normalize(root, state, options, values, *, review=None):
    from .pilot import lock, running

    if options.restore == "":
        raise ValueError("A restore transaction ID is required.")

    if review and (not options.apply or not options.restore or options.manifest is not None
                   or not sys.stdin.isatty() or not sys.stdout.isatty()):
        raise ValueError("A confirmed terminal review is required.")

    def phase(approved=None):
        with lock(state / "operation.lock"):
            record = running(state)
            if record and record["root"] != str(root):
                raise ValueError("The running pilot uses another FITS root.")
            return locked_phase(root, state, options, values, record, approved, review=review)

    plan = phase()
    if plan is None:
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Interactive --apply needs a TTY. For scripts review and specify --manifest.")
    try:
        answer = input(f"Apply changes to {len(plan[1])} FITS files? [y/N]: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        print("Cancelled. No changes.")
        return
    phase(plan)


def locked_phase(root, state, options, values, record, approved, *, review=None):
    from .pilot import configuration, update

    index = state / "index.zip"
    automatic = options.manifest is None and approved is None and review is None
    scripted_write = options.apply and options.manifest is not None
    if scripted_write:
        permission(values, root, record)
    with (
        refresh_lock(index),
        publication_lock(root, index, readonly=not scripted_write) as parent,
    ):
        if configuration(quiet=True) != values:
            raise ValueError("Configuration changed. Review the plan again.")
        try:
            report = current(state, options.manifest, index, automatic=automatic)
        except (KeyError, AttributeError, TypeError, json.JSONDecodeError, FileNotFoundError) as exc:
            raise ValueError(
                "Invalid or missing MOLECULE report. Check private state and run molecule-report."
            ) from exc
        if review:
            if options.restore != review.details["transaction"] or not review.details["available"]:
                stale()
            backups = review.recheck(root, index, values, report)
        snapshot = {}
        stats = refresh_locked(root, index, snapshot, parent_fd=parent, require_unchanged=review is not None)
        if report is None or stats["published"]:
            if not automatic:
                stale()
            invalidate(state)
            publish_report(root, index, snapshot, stats, parent_fd=parent)
            report = current(state, None, index)
        products = report.pop("products")
        if any(old != fresh for old, fresh in zip(products, rows(**snapshot), strict=True)):
            stale()
        if not review:
            backups = originals(index, root, options.restore) if options.restore else {}
        selected = selection(options, products, backups, display=None if approved or review else (root, index, report))
        if review and {r["path"] for r in selected} != set(review.observations):
            stale()
        del products, snapshot["entries"], snapshot["cache"]
        plan = (report["manifest_digest"], tuple(r["observation_id"] for r in selected), backups,
                report["verification"])
        if approved is not None and approved != plan:
            stale()
        if not options.apply:
            print("Dry run")
            return
        if not report["complete"]:
            raise ValueError("Incomplete audit. Resolve skipped entries and read errors first.")
        if not selected:
            return
        if not scripted_write:
            permission(values, root, record)
        if len(selected) > upload_file_limit(values["RT4_ARCHIVE_MAX_UPLOAD_FILES"]):
            raise ValueError("Selection exceeds archive batch limit")
        replacement.check_space(
            root,
            index,
            [
                (
                    dict(size_bytes=r["stat"][2] + 2880),
                    dict(destination=r["path"], stat=r["stat"], size_bytes=r["stat"][2]),
                )
                for r in selected
            ],
            staging_bytes=sum(r["stat"][2] + 4096 for r in selected) + max(r["stat"][2] for r in selected),
        )
        if automatic:
            return plan
        tx = uuid4().hex
        versions = replacement.history(index, root, tx, create=True)
        replacement.sync_directory(versions.parent)
        with TemporaryDirectory(dir=state) as temp:
            scratch = Path(temp)
            records = [
                prepare(
                    root,
                    versions,
                    scratch,
                    r,
                    snapshot["registry"],
                    backups.get(r["path"]),
                    acknowledge_conflict=options.acknowledge_conflict,
                )
                for r in selected
            ]
            operator = pwd.getpwuid(os.getuid()).pw_name
            manifest = dict(
                policy(snapshot["registry"]),
                transaction=tx,
                root=str(root),
                operator=operator,
                operation="restore-molecule" if backups else "normalize-molecule",
                restore=options.restore,
                application_version=report["application"],
                audit_id=report["id"],
                identification_policy=IDENTIFICATION_POLICY,
                transition_digest=report["registry_digest"],
                utc=datetime.now(timezone.utc).isoformat(),
                observations=records,
            )

            def incoming(row):
                active = configuration(quiet=True)
                permission(active, root, record)
                if active != values or sha256(registry_path().read_bytes()).hexdigest() != report["yaml_sha256"]:
                    stale()
                return scratch / row["backup"]

            replacement.commit(
                root, index, parent, versions, manifest, report["generation"], operator, incoming, lambda *_: None
            )
            print(
                f"Committed MOLECULE transaction {tx}\nModified FITS: {len(records)}"
                + ("" if review else f"\nBackup directory: {versions}"),
                flush=True,
            )
            if not options.restore:
                print(f"Restore: ./start_archive.sh normalize-molecule --restore {tx} --apply", flush=True)
    update(root, state, quiet=review is not None)
