"""One-request handoff from the integrated reducer to the signed viewer workspace."""

from contextlib import ExitStack, contextmanager
import os
import re

from flask import jsonify, request
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import RequestEntityTooLarge

from .api.services import physical_series
from .datasets import ViewerError
from .main.routes import admit, check_mutation


def references(identifier, limit):
    form = request.form
    if identifier is not None:
        fields = {"csrf", "revision", "product", "reduction_revision"}
        if set(form) != fields or any(len(form.getlist(k)) != 1 for k in fields):
            raise ViewerError("invalid_request", "Send one finalized product and both revisions.", 400)
        return [(identifier, form["reduction_revision"], form["product"])]

    selected = form.getlist("selection")
    if (set(form) != {"csrf", "revision", "selection"} or len(form.getlist("csrf")) != 1
            or len(form.getlist("revision")) != 1 or not 1 <= len(selected) <= limit):
        raise ViewerError("invalid_request", "Send a selection of completed observations and the viewer revision.", 400)
    result = []
    seen = set()
    for value in selected:
        match = re.fullmatch(r"([0-9a-f]{48}):([0-9]{1,20}):([0-9a-f]{48})", value)
        if not match or match[1] in seen:
            raise ViewerError("invalid_request", "Select each completed observation once.", 400)
        seen.add(match[1])
        result.append(match.groups())
    return result


def open_product(viewer, reviews, owner, identifier, export_filename):
    # The reducer has verified its own signed session and CSRF header. Bind the
    # same request to Flask's viewer session interface before parsing the form.
    if request.mimetype != "application/x-www-form-urlencoded":
        return jsonify(error="Send a product reference."), 415
    with viewer.request_context(request.environ.copy()):
        limit = 4096 if identifier is not None else 4096 + 160 * reviews.max_entries
        if request.max_content_length is None or request.max_content_length > limit:
            request.max_content_length = limit
        try:
            expected = check_mutation()
            selected = references(identifier, reviews.max_entries)
            admit_products(reviews, owner, selected, export_filename, expected, bulk=identifier is None)
        except ViewerError as exc:
            return jsonify(error=str(exc), kind=exc.code), exc.status
        except RequestEntityTooLarge:
            return jsonify(error="The product request exceeds the request limit."), 413
        except (OSError, MemoryError):
            return jsonify(error="Could not open the selected FITS in the viewer."), 503
        return jsonify(opened=True)


def admit_products(reviews, owner, selected, export_filename, expected, *, bulk):
    sources = []

    def check(entries, index):
        identifier, revision, token = selected[index]
        entry = entries.get(identifier)
        label = f"Selection {index + 1}"
        if entry:
            label += f" ({entry.filename})"
        if not (entry and entry.metadata.get("completed") and entry.downloadable(token)):
            raise ViewerError("unavailable", f"{label} is no longer current or has expired. Review the selection.", 404)
        if str(entry.revision) != revision:
            raise ViewerError("stale", f"{label} changed. Reopen its final spectra.", 409)
        if bulk and not entry.matches_download():
            raise ViewerError("stale", f"{label} was replaced. Reopen its final spectra.", 409)
        return entry, label

    @contextmanager
    def publish_guard(dataset):
        if bulk:
            # The native viewer permits different grids across observations.
            # Use its actual decoded units, transition and frame checks.
            try:
                physical_series(dataset)
            except ViewerError as exc:
                if exc.code == "unit_mismatch":
                    raise ViewerError(exc.code, "Select a single FITS amplitude unit. K and Jy cannot be combined.") from exc
                raise
        with reviews.workspace(owner) as entries:
            for index, source in enumerate(sources):
                entry, label = check(entries, index)
                opened = os.fstat(source.stream.fileno())
                if not os.path.samestat(opened, entry.result.stat()):
                    raise ViewerError("stale", f"{label} was replaced. Reopen its final spectra.", 409)
            yield

    # Pin every file, release the reducer lock for decoding and recheck the
    # complete selection under one lock through viewer publication.
    with ExitStack() as stack:
        with reviews.workspace(owner) as entries:
            for index in range(len(selected)):
                entry, label = check(entries, index)
                try:
                    stream = stack.enter_context(entry.result.open("rb"))
                except OSError:
                    raise ViewerError("unavailable", f"{label} could not be opened.", 503) from None
                sources.append(FileStorage(stream, export_filename(entry)))
        admit(expected, sources, publish_guard=publish_guard)
