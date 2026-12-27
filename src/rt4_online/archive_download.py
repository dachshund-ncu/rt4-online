"""Original FITS delivery from one authorized archive selection."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
import re
import stat
from tempfile import TemporaryFile
from unicodedata import normalize
from urllib.parse import quote
from zipfile import ZipFile, ZipInfo

from flask import Response
from werkzeug.utils import secure_filename

from .archive import select_archive
from .datasets import ViewerError
from .flags import FITS_NAME

BLOCK = 256 * 1024


def stale():
    return ViewerError("archive_changed", "Archive changed or unavailable. Refresh the selection and try again.", 409)


def resolve(choices, generation, ids):
    selection = select_archive(choices, ids)
    if selection is None:
        raise ViewerError("archive_unavailable", "Selection unavailable. Refresh Archive.", 404)
    digest = sha256(json.dumps([generation, ids]).encode())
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


def prepare(output, selection, members):
    if len(members) == 1:
        member, = members
        return basename(member), "application/fits", [copy_member(member, output)]
    seen = set()
    stats = []
    with ZipFile(output, "w", allowZip64=True) as archive:
        for i, member in enumerate(members, 1):
            name = basename(member)
            key = normalize("NFC", name).casefold()
            if key in seen:
                name = f"epoch-{i}/{name}"
            seen.add(key)
            info = ZipInfo(name)
            info.file_size = member.size_bytes
            with archive.open(info, "w") as stream:
                stats.append(copy_member(member, stream))
    source, band = selection.datasets[0].location
    label = "_".join([source or selection.source_label, band or "archive", selection.transition_label])
    return (secure_filename(label)[:160] or "observations") + ".zip", "application/zip", stats


def attachment(resources, selection, members, size, revalidate):
    # Finish the central directory and verify membership before committing HTTP headers.
    with ExitStack() as stack:
        stack.enter_context(resources.begin("download", memory=2 * BLOCK + 2048 * len(members),
                                            temp=size + 1024 * len(members) + 4096))
        output = stack.enter_context(TemporaryFile())
        name, mime, stats = prepare(output, selection, members)
        length = output.tell()
        output.seek(0)
        for member, before in zip(members, stats, strict=True):
            with member._open() as source:
                after = os.fstat(source.fileno())
                if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns:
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
