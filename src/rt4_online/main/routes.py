"""Render the existing viewer and handle workspace mutations."""

from contextlib import nullcontext
from hashlib import sha256
from secrets import compare_digest, token_hex
from time import monotonic

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from ncu_salsa_rt4.fits_spectrum import EDGE_CHANNELS
from ncu_salsa_rt4.noise import CLIPPED_NOISE

from ..archive import (ApprovedDataset, ArchiveCollection, ArchiveConfigError, ArchiveMemberError,
                       catalogue_sources, collection_filters, select_archive)
from ..api.services import physical_series
from ..datasets import STORAGE_FULL, ViewerError, load_dataset
from ..flags import ArchiveFlags, archive_exclusions, filter_uploads, FITS_NAME, MAX_FLAG_BYTES
from ..operations import events
from ..uploads import READ_BLOCK, UploadSpool

bp = Blueprint("main", __name__)
BRAND = {
    "name": "RT4SV++ Online",
    "icon": "icons/deathstaradder.svg",
}


def ensure_session():
    if "workspace" not in session:
        session["workspace"] = token_hex(32)
        session["csrf"] = token_hex(32)
        if current_app.config["INITIAL_FITS"]:
            session["seed_pending"] = True


def current_revision():
    owner = session.get("workspace")
    if owner is None:
        return None
    return current_app.extensions["workspaces"].current(owner, current_app.config["WORKSPACE_TTL"])


def replace_revision(expected, dataset, *, flags=None, expected_entry=None, source_products=None):
    return current_app.extensions["workspaces"].replace(
        session["workspace"], expected, dataset,
        ttl=current_app.config["WORKSPACE_TTL"],
        capacity=current_app.config["WORKSPACE_CAPACITY"],
        flags=flags, expected_entry=expected_entry, source_products=source_products,
    )


def admit(expected, sources, noise_estimator=CLIPPED_NOISE, *, publish_guard=nullcontext, products=None):
    with current_app.extensions["resources"].begin("load") as reservation:
        archive_source = sources if isinstance(sources, (ApprovedDataset, ArchiveCollection)) else None
        if archive_source:
            sources = archive_source.members
        started = monotonic()
        try:
            dataset = load_dataset(
                sources,
                max_files=current_app.config["FITS_MAX_FILES"],
                max_bytes=current_app.config["FITS_MAX_BYTES"],
                max_samples=current_app.config["FITS_MAX_SAMPLES"],
                reservation=reservation, noise_estimator=noise_estimator,
            )
        finally:
            events.info("FITS load elapsed=%.3fs", monotonic() - started)
        flags = ArchiveFlags.from_archive(dataset, archive_source, reservation) if archive_source else None
        if flags is not None:
            dataset = flags.active_dataset()
            if isinstance(archive_source, ArchiveCollection):
                try:
                    physical_series(dataset)
                except ViewerError as exc:
                    raise ViewerError(exc.code, f"{exc} Select compatible aliases in Object filter.", exc.status) from exc
        with publish_guard(dataset):
            # Sorting by MJD may reorder the inputs, including files with identical names.
            refs = {oid: products[dataset.spectrum(oid).viewer_input_index]
                    for oid in dataset.observation_ids} if products else None
            return replace_revision(expected, dataset, flags=flags, source_products=refs)


def render_view(revision=None, message=None, status=200):
    dataset_url = None
    if revision:
        dataset_url = url_for("api.dataset", dataset_id=revision.dataset.id, revision=revision.revision)
    return render_template(
        "index.html", brand=BRAND, dataset_url=dataset_url, edge_channels=EDGE_CHANNELS,
        archive_enabled="archive" in current_app.extensions,
        source_fits=bool(revision and revision.source_products),
        flag_count=len(revision.flags.excluded) if revision and revision.flags else 0,
        archive_flags=revision and revision.flags and revision.flags.source is not None,
        pending_flags=revision and revision.flags and revision.flags.excluded != revision.flags.archived,
        revision=revision.revision if revision else "",
        csrf=session.get("csrf", ""), message=message,
    ), status


def check_mutation():
    token = session.get("csrf")
    candidate = request.form.get("csrf", "")
    if not token or not compare_digest(token.encode(), candidate.encode()):
        raise ViewerError("invalid_session", "Reload the viewer before changing your dataset.", 403)
    expected = request.form.get("revision", "")
    current = current_revision()
    if expected != (current.revision if current else ""):
        raise ViewerError("stale_workspace", "The workspace changed or expired. Reload the page and try again.", 409)
    return expected


@bp.after_request
def no_cache_view(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def index():
    ensure_session()
    current = current_revision()
    if session.pop("seed_pending", False) and current is None:
        try:
            return render_view(admit("", current_app.config["INITIAL_FITS"]))
        except ViewerError as exc:
            return render_view(message=str(exc), status=exc.status)
        except MemoryError:
            return render_view(message="The server ran out of memory while loading the dataset.", status=503)
    return render_view(current)


def upload_error(message, status, code=None, details=None):
    if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json":
        return jsonify(error={"message": message, "code": code, "resources": details}), status
    return render_view(current_revision(), message, status)


def parse_upload(reservation):
    length = request.content_length
    limit = current_app.config["MAX_CONTENT_LENGTH"]
    if limit is not None and length is not None and length > limit:
        raise RequestEntityTooLarge()
    budget = length or READ_BLOCK
    multipart = request.mimetype == "multipart/form-data"
    reservation.resize(memory=2 * budget + 4 * READ_BLOCK, temp=budget if multipart else 0)
    if not multipart:
        return check_mutation()
    spool = UploadSpool(request.stream, reservation, length)
    request.environ["rt4.upload_spool"] = spool
    request.stream = spool
    return check_mutation()


@bp.post("/load_fits_file")
def load_fits_file():
    try:
        if not session.get("csrf"):
            raise ViewerError("invalid_session", "Reload the viewer before changing your dataset.", 403)
        with current_app.extensions["resources"].begin("upload") as reservation:
            try:
                expected = parse_upload(reservation)
                uploads = [file for file in request.files.getlist("fits_spectral_file") if file.filename]
                spool = request.environ.get("rt4.upload_spool")
                if spool is not None:
                    spool.file.flush()
                reservation.materialized()
                flags = request.files.getlist("flag_file")
                if len(flags) > 1 or (flags and FITS_NAME.search(flags[0].filename)):
                    raise ViewerError("invalid_flags", "Choose one auxiliary flag file.")
                if flags:
                    stream = flags[0].stream
                    size = stream.seek(0, 2)
                    stream.seek(0)
                    if size > MAX_FLAG_BYTES:
                        raise ViewerError("flag_too_large", "Flag lists must be at most 1 MiB.", 413)
                    # Bound temporary text, split lines, and basename set allocations.
                    reservation.resize(memory=40 * size + 64 * 1024)
                uploads, excluded = filter_uploads(uploads, flags[0] if flags else None)
                reservation.materialized()
                admit(expected, uploads, request.form.get("noise_estimator", CLIPPED_NOISE))
            finally:
                spool = request.environ.pop("rt4.upload_spool", None)
                if spool is not None:
                    spool.file.close()
    except ViewerError as exc:
        return upload_error(str(exc), exc.status, exc.code, getattr(exc, "details", None))
    except OSError as exc:
        if exc.errno not in STORAGE_FULL:
            raise
        return upload_error("Temporary storage filled while parsing the upload. Free space and try again.", 503)
    except MemoryError:
        return upload_error("The server ran out of memory while loading the dataset. Close a dataset or choose a smaller series.", 503)
    if request.accept_mimetypes.best_match(["text/html", "application/json"]) == "application/json":
        return jsonify(location=url_for("main.index"), **({"excluded": excluded, "remaining": len(uploads)} if flags else {}))
    return redirect(url_for("main.index"), code=303)


def archive_snapshot(*, reviewed=False):
    archive = current_app.extensions.get("archive")
    if archive is None:
        abort(404)
    if isinstance(archive, dict):
        return archive, None, ""
    try:
        (choices, generated), version = archive.snapshot(versioned=True)
        stamp = sha256(str(version).encode()).hexdigest()
        if reviewed and request.headers.get("X-Archive-Catalogue", stamp) != stamp:
            raise ViewerError("archive_changed", "Archive changed. Refresh Archive and check the selection.", 409)
        return choices, generated, stamp
    except ArchiveConfigError as exc:
        raise ViewerError("archive_index", "The live archive index is unavailable.", 503) from exc


@bp.get("/archive")
def archive_catalogue():
    try:
        archive, generated, stamp = archive_snapshot(reviewed=True)
    except ViewerError as exc:
        return str(exc), exc.status
    # A direct visit establishes ownership but leaves any CLI seed for the viewer.
    ensure_session()
    current = current_revision()
    imports = current_app.extensions.get("imports")
    if imports:
        from ..archive_matching import available
    return render_template(
        "archive.html", uploads=imports and available(imports.archive, archive), brand=BRAND, archive_enabled=True, archive_page=True,
        archive_choices=archive, sources=catalogue_sources(archive), filters=collection_filters(archive),
        generated=generated, catalogue_stamp=stamp, csrf=session["csrf"],
        revision=current.revision if current else "",
    )


@bp.post("/archive/flag-counts")
def flag_counts():
    """Legacy pinned manifests lack counts. Read only the requested, verified sidecars on demand."""
    try:
        check_mutation()
        archive, _, _ = archive_snapshot(reviewed=True)
        ids = request.form.getlist("dataset_id")
        if not select_archive(archive, ids):
            raise ViewerError("archive_unavailable", "Selection unavailable. Refresh Archive.", 404)
        counts = {}
        for key in ids:
            part = archive[key]
            if part.excluded_count is not None:
                counts[key] = part.excluded_count
            else:
                with current_app.extensions["resources"].begin("load") as reservation:
                    names = archive_exclusions(part.flag_file, reservation)
                counts[key] = sum(m.filename in names for m in part.members)
        return jsonify(counts=counts)
    except ArchiveMemberError:
        return jsonify(error="Archive flags changed. Refresh Archive."), 409
    except ViewerError as exc:
        return jsonify(error=str(exc)), exc.status


@bp.post("/archive/open")
def open_archive():
    if "archive" not in current_app.extensions:
        abort(404)
    if request.mimetype != "application/x-www-form-urlencoded":
        abort(415)
    try:
        expected = check_mutation()
        archive, _, _ = archive_snapshot(reviewed=True)
        ids = request.form.getlist("dataset_id")
        selection = select_archive(archive, ids)
        if selection is None:
            raise ViewerError("archive_unavailable", "This archive dataset is unavailable.", 404)
        admit(expected, selection)
    except ArchiveMemberError as exc:
        return jsonify(error={"code": "archive_member", "message": str(exc)}), 409
    except ViewerError as exc:
        return jsonify(error={"code": exc.code, "message": str(exc)}), exc.status
    except MemoryError:
        return jsonify(error={"code": "operation_memory", "message": "Insufficient memory to open the archive dataset."}), 503
    return jsonify(location=url_for("main.index"))


@bp.post("/close_dataset")
def close_dataset():
    try:
        replace_revision(check_mutation(), None)
    except ViewerError as exc:
        return render_view(current_revision(), str(exc), exc.status)
    return redirect(url_for("main.index"), code=303)


@bp.app_errorhandler(RequestEntityTooLarge)
def request_limit(_error):
    return upload_error("The upload exceeds the request limit. Choose fewer or smaller FITS files.", 413)


@bp.post("/archive/download/list", defaults={"listing": True})
@bp.post("/archive/download", defaults={"listing": False})
def download_archive(listing):
    from .. import archive_download as downloads

    if "archive" not in current_app.extensions:
        abort(404)
    if request.mimetype != "application/x-www-form-urlencoded":
        abort(415)
    if request.max_content_length is None or request.max_content_length > 512 * 1024:
        request.max_content_length = 512 * 1024
    try:
        form = request.form
        token = session.get("csrf")
        if not token or not compare_digest(token.encode(), form.get("csrf", "").encode()):
            raise ViewerError("invalid_session", "Session expired. Refresh Archive.", 403)
        allowed = {"csrf", "dataset_id"}
        if not listing:
            allowed.update(("selection", "observation"))
        if set(form) - allowed or len(form.getlist("csrf")) != 1:
            raise ViewerError("archive_selection", "Invalid archive selection.", 400)
        ids = form.getlist("dataset_id")
        choices, generation, _ = archive_snapshot(reviewed=True)
        selection, stamp = downloads.resolve(choices, generation, ids)
        if listing:
            return jsonify(downloads.listing(selection, stamp))
        if form.getlist("selection") != [stamp]:
            raise downloads.stale()
        members, size = downloads.subset(selection, form.getlist("observation"), current_app.config)

        def revalidate():
            current, published, _ = archive_snapshot()
            if current is not choices or published != generation:
                raise downloads.stale()

        return downloads.attachment(current_app.extensions["resources"], selection, members, size, revalidate,
                                    live=generation is not None, max_bytes=current_app.config["ARCHIVE_DOWNLOAD_MAX_BYTES"])
    except (OSError, ArchiveMemberError, ViewerError, RequestEntityTooLarge) as exc:
        if isinstance(exc, RequestEntityTooLarge):
            error = ViewerError("download_limit", "Selection too large. Select fewer observations.", 413)
        else:
            error = exc if isinstance(exc, ViewerError) else downloads.stale()
        if listing:
            return jsonify(error={"code": error.code, "message": str(error)}), error.status
        return current_app.response_class(str(error), status=error.status, mimetype="text/plain")
