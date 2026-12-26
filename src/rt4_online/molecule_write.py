"""Local operator only. Stage header-only edits and commit through archive replacement."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import pwd
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from astropy.io import fits
from fitsio import FITS

from . import archive_replacement as replacement
from .archive import upload_file_limit
from .archive_import import inode, verify_staged
from .archive_live import fingerprint, publication_lock, refresh_lock, refresh_locked
from .archive_matching import replaceable_file, stale
from .archive_pilot import read_observation
from .archive_write import directory
from .molecule import diagnose, policy, rows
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


def current(state, path, index):
    from .pilot import private_file

    pointer = state / "molecule-current.json"
    private_file(pointer)
    stamp = json.loads(pointer.read_bytes())
    expected = state / ("molecule-" + UUID(stamp["id"]).hex) / "manifest.json"
    if (path and path.absolute() != expected) or expected.resolve() != expected:
        raise ValueError("Use the current private manifest")
    private_file(expected)
    raw = expected.read_bytes()
    if sha256(raw).hexdigest() != stamp["sha256"]:
        raise ValueError("Modified MOLECULE manifest")
    report = json.loads(raw)
    if (
        report["id"] != stamp["id"]
        or report["generation"] != fingerprint(index.lstat())
        or not policy(load_registry()).items() <= report.items()
    ):
        stale()
    return report


def permission(values, root, record):
    if (
        values["RT4_ARCHIVE_ALLOW_UPLOADS"] != "1"
        or values["RT4_ARCHIVE_ALLOW_REPLACEMENTS"] != "1"
        or not root.stat().st_mode & 0o222
        or not os.access(root, os.W_OK)
        or not hasattr(os, "O_TMPFILE")
        or not Path("/proc/self/fd").is_dir()
        or record
        and not {"--allow-uploads", "--allow-replacements", "--archive-enable-all"} <= set(record["argv"])
    ):
        raise ValueError("Upload and replacement permissions required for this archive and running pilot")


def originals(index, root, transaction):
    folder = replacement.history(index, root, transaction)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    if (
        manifest.get("operation") != "normalize-molecule"
        or manifest["root"] != str(root)
        or manifest["transaction"] != transaction
        or json.loads((folder / "outcome.json").read_bytes())["outcome"] != "committed"
    ):
        raise ValueError("Expected a committed normalization for this archive")
    return {r["destination"]: (folder / (UUID(r["id"]).hex + ".fits"), r) for r in manifest["observations"]}


def selection(options, products, backups):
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
    counts = Counter()
    for r in products:
        if any(r.get(k) not in choices for k, choices in filters.items()):
            continue
        if options.restore:
            if r["path"] not in backups:
                continue
            if r["block"] or r["sha256"] != backups[r["path"]][1]["new"]["sha256"]:
                stale()
        elif not (r["action"] == "eligible" or r["action"] == "confirm" and options.acknowledge_conflict):
            counts[r["action"]] += 1
            continue
        selected.append(r)
        counts[str(r["labels"]) + " -> " + ("original" if options.restore else r["proposed"])] += 1
    print(f"MOLECULE plan: {len(selected)} products. {dict(counts)}", flush=True)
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


def normalize(root, state, options, values, record):
    from .pilot import configuration, update

    index = state / "index.zip"
    if options.apply:
        permission(values, root, record)
        if not options.manifest:
            raise ValueError("--apply requires --manifest")
    with refresh_lock(index), publication_lock(root, index, readonly=not options.apply) as parent:
        report = current(state, options.manifest, index)
        backups = originals(index, root, options.restore) if options.restore else {}
        snapshot = {}
        if refresh_locked(root, index, snapshot, parent_fd=parent)["published"]:
            stale()
        products = report.pop("products")
        if any(old != fresh for old, fresh in zip(products, rows(**snapshot), strict=True)):
            stale()
        selected = selection(options, products, backups)
        del products, snapshot["entries"], snapshot["cache"]
        if not options.apply or not selected:
            print("Dry run" if not options.apply else "No changes")
            return
        if not report["complete"]:
            raise ValueError("Incomplete audit. Resolve skipped entries and read errors first.")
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
            print(f"Committed MOLECULE transaction {tx}", flush=True)
    update(root, state)
