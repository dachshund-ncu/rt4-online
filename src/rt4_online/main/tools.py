"""Private, request-scoped AVR preview and conversion. No workspace mutations."""

from contextlib import ExitStack
from dataclasses import asdict
import json
from pathlib import Path
from secrets import compare_digest
from tempfile import TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from flask import Blueprint, Response, current_app, render_template, request, session
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from ncu_salsa_rt4.avr import AvrError, avr_fits_bytes, read_avr

from ..archive import FILENAME_MISMATCH
from ..archive_pilot import NAME
from ..datasets import ViewerError
from ..resources import MiB
from ..uploads import READ_BLOCK, UploadSpool
from .routes import BRAND, ensure_session

bp = Blueprint("tools", __name__, url_prefix="/tools")
PROGRESS = "application/vnd.rt4.avr-stream"


def limit(key, ceiling):
    configured = current_app.config[key]
    return ceiling if configured is None else min(ceiling, configured)


def limits():
    return min(limit("FITS_MAX_FILES", 1024), limit("MAX_FORM_PARTS", 1024)), limit("FITS_MAX_BYTES", 128 * MiB)


@bp.get("")
def tools():
    ensure_session()
    count, size = limits()
    return render_template("tools.html", brand=BRAND, csrf=session["csrf"], max_files=count, max_bytes=size)


@bp.after_request
def private(response):
    response.cache_control.no_store = True
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@bp.errorhandler(ViewerError)
def rejected(error):
    return {"error": str(error)}, error.status


@bp.errorhandler(OSError)
def storage_error(error):
    return {"error": "Temporary storage unavailable. Try a smaller batch or contact the operator."}, 503


@bp.errorhandler(RequestEntityTooLarge)
def too_large(error):
    return {"error": "Upload exceeds the configured request or file count limit."}, 413


def uploads(stack):
    token = request.headers.get("X-CSRF-Token", "")
    if (not session.get("workspace") or not token or not token.isascii()
            or not compare_digest(session.get("csrf", ""), token)):
        raise ViewerError("invalid_session", "Reload Tools to renew your session.", 403)
    if request.mimetype != "multipart/form-data":
        raise ViewerError("avr_type", "Choose AVR files to upload.", 415)
    count, size = limits()
    length = request.content_length
    if length is None or length > limit("MAX_CONTENT_LENGTH", size + 2 * MiB):
        raise RequestEntityTooLarge()
    request.max_form_parts = count
    request.max_form_memory_size = limit("MAX_FORM_MEMORY_SIZE", 256 * 1024)
    resources = current_app.extensions["resources"]
    ticket = stack.enter_context(resources.begin("avr", memory=8 * MiB + 8192 * count, temp=length))
    with resources.begin("upload", memory=2 * length):
        spool = UploadSpool(request.stream, ticket, length)
        stack.callback(spool.file.close)
        request.environ["rt4.upload_spool"] = request.stream = spool
        files = request.files.getlist("files")
        if not files or request.form or set(request.files) != {"files"}:
            raise ViewerError("avr_files", "Choose one or more files.", 400)
        if len(files) > count or spool.offset > size:
            raise RequestEntityTooLarge()
        spool.file.flush()
    # Reserve for archive entries, report and the reader's temporary FITS copy.
    ticket.resize(memory=8 * MiB + 8192 * len(files), temp=length + (len(files) + 1) * 65536)
    return files


def output_name(filename, used):
    stem = secure_filename(Path(filename).stem)[:160] or "observation"
    candidate = stem + ".fits"
    n = 1
    while candidate.casefold() in used:
        n += 1
        candidate = f"{stem}-{n}.fits"
    used.add(candidate.casefold())
    return candidate


def process(upload, used, convert):
    filename = (upload.filename or "").replace("\\", "/").split("/")[-1]
    row = dict(filename=filename[:255], output=None, warnings=[], metadata=None)
    try:
        if not filename.strip(" .") or len(filename) > 255 or not filename.isprintable():
            raise AvrError("Invalid input filename.")
        obs = read_avr(upload.stream, filename=filename)
        row.update(metadata=asdict(obs.metadata), warnings=obs.warnings)
        data = avr_fits_bytes(obs) if convert else None
        row.update(status="converted" if convert else "ready", output=output_name(filename, used))
        prefix = NAME.fullmatch(row["output"])
        if prefix and prefix[1] != obs.metadata.source:
            row["warnings"] += (FILENAME_MISMATCH + ". Check the source before archive submission.",)
        return row, data
    except AvrError as exc:
        row.update(status="failed", error=str(exc))
        return row, None


def line(value):
    return (json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n").encode()


def generate(files, output, progress, disconnected):
    multi = len(files) > 1
    used, rows = set(), []
    with ExitStack() as stack:
        archive = stack.enter_context(ZipFile(output, "w", ZIP_DEFLATED)) if multi else None
        for upload in files:
            if disconnected():
                return
            row, data = process(upload, used, True)
            if data is not None:
                if multi:
                    archive.writestr(row["output"], data)
                else:
                    output.write(data)
            rows.append(row)
            if progress:
                yield line(row)
        summary = dict(total=len(rows), successful=len(used), failed=len(rows) - len(used),
                       warnings=sum(len(r["warnings"]) for r in rows))
        if multi:
            archive.writestr("report.json", line(dict(summary, files=rows)))
    output.seek(0, 2)
    if progress:
        yield line(dict(summary, bytes=output.tell(), download="avr.zip" if multi else rows[0]["output"]))
    output.seek(0)
    while block := output.read(READ_BLOCK):
        yield block


@bp.post("/avr/<any(inspect,convert):operation>")
def avr(operation):
    with ExitStack() as stack:
        files = uploads(stack)
        if operation == "inspect":
            used = set()
            return {"files": [process(f, used, False)[0] for f in files]}
        stack.enter_context(current_app.extensions["resources"].begin("export"))
        progress = request.headers.get("Accept") == PROGRESS
        if not progress and len(files) == 1:
            row, data = process(files[0], set(), True)
            if data is None:
                return row, 422
            response = Response(data, mimetype="application/fits")
            response.headers.set("Content-Disposition", "attachment", filename=row["output"])
            return response

        output = stack.enter_context(TemporaryFile())
        disconnected = request.environ.get("waitress.client_disconnected", lambda: False)
        response = Response(generate(files, output, progress, disconnected),
                            mimetype=PROGRESS if progress else "application/zip")
        if not progress:
            response.headers.set("Content-Disposition", "attachment", filename="avr.zip")
        # Transfer ownership to WSGI even if the generator is never advanced.
        response.call_on_close(stack.pop_all().close)
        return response
