"""Original FITS delivery from one authorized archive selection."""

from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryFile
from unicodedata import normalize
from urllib.parse import quote
from zipfile import ZipFile, ZipInfo

from flask import Response
from werkzeug.utils import secure_filename

from .archive import ArchiveFile, FLAG_FILENAME
from .archive_index import ArchiveSnapshot
from .datasets import ViewerError
from .flags import FITS_NAME, MAX_FLAG_BYTES, exclusions

BLOCK = 256 * 1024


def stale():
    return ViewerError("archive_changed", "Archive changed or unavailable. Refresh the selection and try again.", 409)


def resolve(snapshot: ArchiveSnapshot, ids):
    selection = snapshot.select(ids)
    if selection is None:
        raise ViewerError("archive_unavailable", "Selection unavailable. Refresh Archive.", 404)
    digest = sha256(json.dumps([snapshot.generation.generated_utc, ids]).encode())
    for part in selection.datasets:
        flag = part.flag_file
        digest.update(json.dumps([part.source_label, flag and [str(flag.path), flag.size_bytes, flag.sha256]]).encode())
    for member in selection.members:
        if (not FITS_NAME.search(member.filename) or
                any(part.casefold() in {"review", "staging", "index.zip.versions", "index.zip.history", "index.zip.imports"}
                    for part in member.path.parts[:-1])):
            raise stale()
        digest.update(json.dumps([str(member.path), member.sha256, member.size_bytes, member.mjd_utc]).encode())
    return selection, digest.hexdigest()


def basename(member):
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", member.filename)
    if name.startswith(".") or re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)\.", name):
        name = "_" + name
    return name


def listing(selection, stamp):
    rows = []
    for i, member in enumerate(selection.members):
        date = member.date_obs
        if not isinstance(date, str) or not re.match(r"^\d{4}-\d\d-\d\d", date):
            from astropy.time import Time
            date = Time(member.mjd_utc, format="mjd", scale="utc").isot
        rows.append(dict(id=i, utc=date, mjd=member.mjd_utc, filename=basename(member), size=member.size_bytes))
    return dict(selection=stamp, observations=rows)


def subset(selection, values, config):
    if not values or len(set(values)) != len(values) or any(
            not re.fullmatch(r"0|[1-9][0-9]{0,8}", v) or int(v) >= len(selection.members) for v in values):
        raise ViewerError("archive_selection", "Select one or more listed observations.", 400)
    members = [selection.members[i] for i in sorted(map(int, values))]
    size = sum(m.size_bytes for m in members)
    if len(members) > config["ARCHIVE_DOWNLOAD_MAX_FILES"] or size > config["ARCHIVE_DOWNLOAD_MAX_BYTES"]:
        raise ViewerError("download_limit", "Download limit exceeded. Select fewer observations.", 413)
    return members, size


def copy_member(member, output):
    remaining = member.size_bytes
    digest = sha256()
    with member._open() as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size != remaining:
            raise stale()
        while remaining:
            chunk = source.read(min(BLOCK, remaining))
            if not chunk:
                raise stale()
            digest.update(chunk)
            output.write(chunk)
            remaining -= len(chunk)
        if digest.hexdigest() != member.sha256 or os.fstat(source.fileno()).st_ctime_ns != before.st_ctime_ns:
            raise stale()
    return before


def flag_sources(selection, members, live):
    selected = {m.path for m in members}
    sources = {}
    absent = set()
    for part in selection.datasets:
        flag = part.flag_file
        for member in part.members:
            if member.path not in selected:
                continue
            if flag:
                sources.setdefault(flag, []).append(member)
            # A pinned snapshot deliberately ignores unapproved files on disk.
            if live:
                for folder in (member.path.parent, Path(*member.path.parts[:2])):
                    path = folder / FLAG_FILENAME
                    if not flag or path != flag.path:
                        absent.add(ArchiveFile(member.root, path, 0, ""))
    return sources, absent


def read_flags(sources, absent):
    flagged = set()
    for candidate in absent:
        try:
            with candidate._open():
                raise stale()
        except FileNotFoundError:
            pass
    for flag, members in sources.items():
        if flag.size_bytes > MAX_FLAG_BYTES:
            raise stale()
        try:
            names = exclusions(BytesIO(flag.verified_bytes()))
        except ViewerError:
            raise stale() from None
        flagged.update(m.path for m in members if m.filename in names)
        del names
    return flagged


def name_key(name):
    return normalize("NFC", name).casefold()


def zip_names(members):
    # Reserve original names first, including any that already look numbered.
    reserved = set()
    folders = {}
    originals = []
    for member in members:
        parts = member.path.parts
        if len(parts) < 3 or any(
                part.startswith(".") or part.endswith((" ", ".")) or
                re.search(r'[\x00-\x1f\x7f<>:"/\\|?*]', part) or
                re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", part)
                for part in parts[:2]):
            raise stale()
        folder = "/".join(parts[:2])
        if folders.setdefault(name_key(folder), folder) != folder:
            raise stale()
        name = basename(member)
        if not FITS_NAME.search(name):
            raise stale()
        originals.append((folder, name))
        if len(name.encode()) <= 255:
            reserved.add((folder, name_key(name)))

    counters = {}
    for folder, name in originals:
        key = folder, name_key(name)
        number = counters.get(key, 1)
        if number > 1 or len(name.encode()) > 255:
            extension = FITS_NAME.search(name)
            while True:
                suffix = f"__{number}{extension.group()}"
                stem = name[:extension.start()].encode()[:255 - len(suffix)].decode(errors="ignore")
                candidate = stem + suffix
                candidate_key = folder, name_key(candidate)
                if candidate_key not in reserved:
                    reserved.add(candidate_key)
                    name = candidate
                    break
                number += 1
        counters[key] = number + 1
        yield folder, name


def prepare(output, selection, members, flagged):
    if len(members) == 1:
        member, = members
        return basename(member), "application/fits", [copy_member(member, output)]
    lists = {}
    stats = []
    with ZipFile(output, "w", allowZip64=True) as archive:
        for member, (folder, name) in zip(members, zip_names(members), strict=True):
            if member.path in flagged:
                lists.setdefault(folder, bytearray()).extend((name + "\n").encode())
            info = ZipInfo(f"{folder}/{name}")
            info.file_size = member.size_bytes
            with archive.open(info, "w") as stream:
                stats.append(copy_member(member, stream))
        for folder, payload in lists.items():
            archive.writestr(ZipInfo(f"{folder}/{FLAG_FILENAME}"), payload)
    source, band = selection.datasets[0].location
    label = "_".join([source or selection.source_label, band or "archive", selection.transition_label])
    return (secure_filename(label)[:160] or "observations") + ".zip", "application/zip", stats


def attachment(resources, selection, members, size, revalidate, *, live, max_bytes):
    # Finish the central directory and verify membership before committing HTTP headers.
    with ExitStack() as stack:
        count = len(members)
        if count == 1:
            memory = 2 * BLOCK + 2048
            overhead = 4096 + 1024
        else:
            # At most 255 bytes per component. Reserve two ZIP64 headers for
            # both FITS and sidecar, plus one UTF-8 flag line per observation.
            overhead = 4096 + 4096 * count
            largest = max((p.flag_file.size_bytes for p in selection.datasets if p.flag_file), default=0)
            memory = 2 * BLOCK + 8192 * count + 40 * min(largest, MAX_FLAG_BYTES)
        stack.enter_context(resources.begin("download", memory=memory, temp=size + overhead))
        sources, absent = flag_sources(selection, members, live) if count > 1 else ({}, set())
        flagged = read_flags(sources, absent)
        output = stack.enter_context(TemporaryFile())
        name, mime, stats = prepare(output, selection, members, flagged)
        length = output.tell()
        if length > max_bytes:
            raise ViewerError("download_limit", "ZIP exceeds the download limit. Select fewer observations.", 413)
        output.seek(0)
        for member, before in zip(members, stats, strict=True):
            with member._open() as source:
                after = os.fstat(source.fileno())
                if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
                    raise stale()
        if read_flags(sources, absent) != flagged:
            raise stale()
        revalidate()
        response = Response(iter(lambda: output.read(BLOCK), b""), mimetype=mime)
        response.content_length = length
        fallback = secure_filename(name) or "observation.fits"
        response.headers.set("Content-Disposition", "attachment", filename=fallback)
        if name != fallback:
            response.headers["Content-Disposition"] += "; filename*=UTF-8''" + quote(name, safe="")
        response.call_on_close(stack.pop_all().close)
        return response
