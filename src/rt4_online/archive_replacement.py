"""Versioned live replacements. Only the atomic live ZIP rename commits a batch."""

from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from shutil import disk_usage
import stat
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

from fitsio import FITS

from .archive_import import inode, pending_path, verify_staged
from .archive_live import fingerprint, metadata, paths, publication_lock, refresh_lock, refresh_locked
from .archive_matching import identity, replaceable_file, stale
from .archive_pilot import stage_file
from .archive_write import atomic_bytes, directory
from .datasets import ViewerError
from .flags import FITS_NAME
from .operations import events
from .transitions import IDENTIFICATION_POLICY, load_registry, require_policy


AVAILABLE = "Replacement available"
CARDS = ("OBJECT", "MOLECULE", "DATE-OBS", "TIME", "TIMESYS", "MJD-OBS", "FREQ", "RESTFRQ", "RESTFREQ",
         "RESTPOL", "RHDIFF", "TRNVER", "TRNSHA", "TRNCONF", "BUNIT", "ORIGIN", "AUTHOR", "VERSION", "SOFTWARE",
         "CREATOR", "CALIB", "NAXIS2", "TELESCOP", "INSTRUME", "SRC_RA", "SRC_DEC", "EQUINOX")
HANDS = ("BBC", "BBCID", "FREQ", "RDECL", "RDECIS", "RCORR", "RCHANG", "TRNID", "TRNMAT", "TUNDIFF", "TUNGRID",
         "CALMETH", "CALCOEF", "CALGEN", "TUNIT", "TTYPE")
FIELDS = set(CARDS) | {f"{name}{hand}" for name in HANDS for hand in (1, 2)}


def scientific(cards, row):
    return dict(mjd_utc=row["mjd_utc"], spectral_sha256=row.get("spectral_sha256"),
                **{hdu: {k: v for k, v in cards.get(hdu, {}).items() if k in FIELDS}
                   for hdu in ("primary", "header")})


def read_science(path, row, *, samples=False):
    with FITS(str(path)) as fits:
        cards = {key: {c["name"]: c["value"] for c in fits[i].read_header_list() if c["name"] in FIELDS}
                 for i, key in enumerate(("primary", "header"))}
        result = scientific(cards, row)
        if samples:
            # Compare the native stored hands, including edges, independently of grid and units.
            table = fits[1].read(columns=["Pol 1", "Pol 2"])
            digest = sha256()
            for hand in ("Pol 1", "Pol 2"):
                digest.update(table[hand].dtype.str.encode())
                digest.update(table[hand].tobytes())
            result["samples_sha256"] = digest.hexdigest()
        return result


def compare(root, target, staged, incoming):
    """Read two verified originals only when an operator opens Inspect."""
    dest = Path(target["destination"])
    result = {}
    with TemporaryDirectory(dir=staged) as scratch, directory(root, dest.parent) as folder:
        source = os.open(staged, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for label, fd, name, expected in (("existing", folder, dest.name, target),
                                               ("incoming", source, incoming["path"], incoming)):
                observed = {}
                path = stage_file(fd, name, Path(scratch) / "snapshot.fits", observed)
                if observed["sha256"] != expected["sha256"]:
                    stale()
                result[label] = read_science(path, expected, samples=True)
                result[label].update(filename=name, sha256=observed["sha256"])
        finally:
            os.close(source)
    return result


def history(index, root, transaction, *, create=False):
    if not re.fullmatch("[0-9a-f]{32}", transaction):
        raise ValueError("Invalid replacement transaction")
    base = index.with_name(index.name + ".versions")
    if root.is_relative_to(base):
        raise ValueError("Version storage cannot contain the live archive")
    for path in (base, base / transaction):
        if create:
            path.mkdir(mode=0o700, exist_ok=path == base)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Version storage must be private and operator-owned")
    return base / transaction


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_record(folder, name, data):
    raw = json.dumps(data, allow_nan=False, default=str, separators=(",", ":")).encode()
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        atomic_bytes(fd, name, raw)
    finally:
        os.close(fd)
    return sha256(raw).hexdigest()


def check_space(root, index, plans, *, staging_bytes=0):
    # Include allocation rounding, history metadata, the next ZIP and a rollback scratch file.
    required = defaultdict(int)
    locations = {}
    state = index.parent.stat().st_dev
    locations[state] = index.parent
    required[state] += index.stat().st_size * 2 + 8 * 1024**2 + staging_bytes
    for row, original in plans:
        dest = root / Path(original["destination"]).parent
        device = original["stat"][0]
        locations.setdefault(device, dest)
        required[state] += original["size_bytes"] + 16384
        required[device] += row["size_bytes"] + 4096
    for device, location in locations.items():
        if disk_usage(location).free < required[device]:
            raise ViewerError("import_disk", "Insufficient space for version history and publication. "
                              "Free space on the archive and state volumes before retrying.", 503)


def backup(root, versions, staging, row, original):
    dest = Path(original["destination"])
    backup_name = row["id"] + ".fits"
    path = versions / backup_name
    with directory(root, dest.parent) as folder:
        info = replaceable_file(folder, dest.name)
        if fingerprint(info) != original["stat"]:
            stale()
        checked = {}
        decoded = stage_file(folder, dest.name, path, checked)
        if checked["sha256"] != original["sha256"] or fingerprint(replaceable_file(folder, dest.name)) != original["stat"]:
            stale()
        with path.open("rb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            os.fsync(stream.fileno())
        verify_staged(path, original)
        previous = read_science(decoded, original)
        if decoded != path:
            decoded.unlink()
        cards = json.loads((staging / row["id"] / "cards.json").read_bytes())
        return dict(id=row["id"], dataset=row["dataset"], identified_transition=row["identified_transition"],
                    destination=str(dest), incoming=row["path"],
                    folder=inode(folder), mode=info.st_mode & 0o777, stat=original["stat"], flagged=row["flagged"],
                    backup=backup_name, previous=dict(previous, sha256=checked["sha256"], size_bytes=info.st_size),
                    new=dict(scientific(cards, row), sha256=row["sha256"], size_bytes=row["size_bytes"]))


def current_digest(folder, dest):
    before = replaceable_file(folder, dest)
    with os.fdopen(os.open(dest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder), "rb") as stream:
        if fingerprint(os.fstat(stream.fileno())) != fingerprint(before):
            stale()
        digest = sha256()
        while block := stream.read(256 * 1024):
            digest.update(block)
    if fingerprint(replaceable_file(folder, dest)) != fingerprint(before):
        stale()
    return digest.hexdigest(), fingerprint(before)


def install(root, record, source, *, undo=False):
    dest = Path(record["destination"])
    temp = ".rt4-swap-" + record["id"]
    with directory(root, dest.parent) as folder:
        if inode(folder) != record["folder"]:
            stale()
        old, new = record["previous"], record["new"]
        if undo:
            # A crash can leave our synced link just before its rename.
            try:
                digest, _ = current_digest(folder, temp)
            except FileNotFoundError:
                pass
            else:
                if digest not in (old["sha256"], new["sha256"]):
                    stale()
                os.unlink(temp, dir_fd=folder)
                os.fsync(folder)
            old, new = new, old
            # Untouched or already restored. Do not require scratch space to skip it.
            if current_digest(folder, dest.name)[0] == new["sha256"]:
                return
        fd = os.open(".", os.O_TMPFILE | os.O_WRONLY, 0o600, dir_fd=folder)
        with os.fdopen(fd, "wb") as stream:
            verify_staged(source, new, stream)
            stream.flush()
            os.fchmod(fd, record["mode"])
            os.fsync(fd)
            digest, before = current_digest(folder, dest.name)
            if undo and digest == new["sha256"]:
                return
            if digest != old["sha256"] or (not undo and before != record["stat"]):
                stale()
            os.link(f"/proc/self/fd/{fd}", temp, dst_dir_fd=folder, follow_symlinks=True)
            if (fingerprint(replaceable_file(folder, dest.name)) != before
                    or not os.path.samestat(replaceable_file(folder, temp), os.fstat(fd))):
                stale()
            os.replace(temp, dest.name, src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)


def complete(index, parent, versions, transaction, outcome):
    write_record(versions, "outcome.json", dict(transaction=transaction, outcome=outcome,
                                                utc=datetime.now(timezone.utc).isoformat()))
    os.unlink(pending_path(index).name, dir_fd=parent)
    os.fsync(parent)
    events.info("Archive replacement transaction=%s outcome=%s", transaction, outcome)


def recover(root, index, parent, pending):
    """Idempotently undo every pre-commit swap, or finalize the committed generation."""
    transaction = pending["transaction"]
    versions = history(index, root, transaction)
    with os.fdopen(os.open(versions / "manifest.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        raw = file.read()
    if sha256(raw).hexdigest() != pending["manifest_sha256"]:
        raise ValueError("Replacement history mismatch")
    manifest = json.loads(raw)
    require_policy(pending)
    require_policy(manifest)
    if manifest["transaction"] != transaction or manifest["root"] != str(root):
        raise ValueError("Replacement history belongs to another transaction")
    with ZipFile(index) as zipped:
        generation = metadata(zipped, root)
        require_policy(generation)
        if generation["transition_digest"] != manifest["transition_digest"]:
            raise ValueError("Replacement registry differs from the published generation.")
        committed = generation["stats"].get("replacement_transaction") == transaction
    if not committed:
        if fingerprint(index.stat(follow_symlinks=False)) != pending["index"]:
            raise ValueError("Unexpected index during replacement recovery")
        for record in manifest["observations"]:
            if (not re.fullmatch("[0-9a-f]{32}", record["id"]) or record["backup"] != record["id"] + ".fits"
                    or not FITS_NAME.search(Path(record["destination"]).name)):
                raise ValueError("Invalid replacement record")
            install(root, record, versions / record["backup"], undo=True)
    complete(index, parent, versions, transaction, "committed" if committed else "rolled_back")
    return committed


def validate_generation(entries, stats, auxiliary, before, manifest):
    require_policy(before)
    require_policy(manifest)
    expected = {(r["dataset"], r["destination"]): r["new"]["sha256"] for r in manifest["observations"]}
    for entry in entries:
        for member in entry["observations"]:
            key = entry["dataset_id"], member["path"]
            if expected.get(key) == member["sha256"]:
                del expected[key]
    if (expected or stats["added"] or stats["removed"] or stats["modified"] != len(manifest["observations"])
            or auxiliary != before["auxiliary"] or before["transition_digest"] != manifest["transition_digest"]):
        stale()
    stats["replacement_transaction"] = manifest["transaction"]


def publish(archive, inventory, batch, selected, peer, *, rotation=None):
    root, index = paths(archive.root, archive.index)
    started = monotonic()
    tx = batch.revision
    with refresh_lock(index), publication_lock(root, index, wait=True) as parent:
        if (fingerprint(index.stat(follow_symlinks=False)) != inventory.version
                or load_registry().digest != inventory.registry.digest):
            stale()
        rows, _ = inventory.classify(batch.entries, batch.names)
        current = {row["id"]: row for row in rows}
        plans = []
        for key in selected:
            row = current[key]
            if (row["status"] != AVAILABLE or batch.targets[key] != (row["destination"], row["previous_sha256"])
                    or archive.enabled is not None and row["dataset"] not in archive.enabled):
                stale()
            verify_staged(batch.path / key / row["path"], row)
            plans.append((row, inventory.targets[identity(row)]))
        if refresh_locked(root, index, parent_fd=parent)["published"]:
            stale()
        check_space(root, index, plans)
        versions = history(index, root, tx, create=True)
        sync_directory(versions.parent)
        os.fsync(parent)
        records = []
        for row, old in plans:
            records.append(backup(root, versions, batch.path, row, old))
            batch.progress = ("Saving original FITS", len(records))
        manifest = dict(transaction=tx, root=str(root), application_version=version("rt4-online"),
                        identification_policy=IDENTIFICATION_POLICY,
                        utc=datetime.now(timezone.utc).isoformat(), transition_digest=inventory.registry.digest,
                        observations=records)
        if rotation is not None:
            manifest["rotation"] = rotation

        def progress(message, count):
            batch.progress = (message, count)

        update = commit(root, index, parent, versions, manifest, inventory.version, peer,
                        lambda r: batch.path / r["id"] / r["incoming"], progress)
        return dict(transaction=tx, committed=selected, seconds=monotonic() - started,
                    index_seconds=monotonic() - update)


def commit(root, index, parent, versions, manifest, generation, peer, incoming, progress):
    """Common journal, conditional swaps, index commit and recovery under both locks."""
    tx, records = manifest["transaction"], manifest["observations"]
    digest = write_record(versions, "manifest.json", manifest)
    if (load_registry().digest != manifest["transition_digest"]
            or fingerprint(index.stat(follow_symlinks=False)) != generation):
        stale()
    pending = dict(operation="replace", transaction=tx, root=str(root), index=generation,
                   identification_policy=IDENTIFICATION_POLICY, manifest_sha256=digest)
    atomic_bytes(parent, pending_path(index).name, json.dumps(pending).encode())
    events.info("Archive replacement transaction=%s peer=%s selected=%d", tx, peer, len(records))
    try:
        for n, record in enumerate(records, 1):
            source = incoming(record)
            install(root, record, source)
            progress("Replacing observations", n)
        progress("Updating index", len(records))
        update = monotonic()
        stats = refresh_locked(root, index, parent_fd=parent, replacement=manifest)
        if not stats["published"]:
            stale()
        complete(index, parent, versions, tx, "committed")
    except Exception:
        if not recover(root, index, parent, pending):
            raise
    return update
