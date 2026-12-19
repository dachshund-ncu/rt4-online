"""One-request handoff from the integrated reducer to the signed viewer workspace."""

from contextlib import contextmanager
import os

from flask import jsonify, request
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import RequestEntityTooLarge

from .datasets import ViewerError
from .main.routes import admit, check_mutation


def open_product(viewer, reviews, owner, identifier, export_filename):
    # The reducer has verified its own signed session and CSRF header. Bind the
    # same request to Flask's viewer session interface before parsing the form.
    if request.mimetype != "application/x-www-form-urlencoded":
        return jsonify(error="Send a product reference."), 415
    with viewer.request_context(request.environ.copy()):
        if request.max_content_length is None or request.max_content_length > 4096:
            request.max_content_length = 4096
        try:
            expected = check_mutation()
            fields = {"csrf", "revision", "product", "reduction_revision"}
            if set(request.form) != fields or any(len(request.form.getlist(k)) != 1 for k in fields):
                return jsonify(error="Send one finalized product and both revisions."), 400
            admit_product(reviews, owner, identifier, export_filename, expected,
                          request.form["product"], request.form["reduction_revision"])
        except ViewerError as exc:
            return jsonify(error=str(exc), kind=exc.code), exc.status
        except RequestEntityTooLarge:
            return jsonify(error="The product request exceeds the request limit."), 413
        except (OSError, MemoryError):
            return jsonify(error="Could not open this FITS in the viewer."), 503
        return jsonify(opened=True)


def admit_product(reviews, owner, identifier, export_filename, expected, token, revision):
    @contextmanager
    def current_product():
        with reviews.current(owner, identifier) as entry:
            if not (entry and entry.metadata.get("completed") and entry.downloadable(token)):
                raise ViewerError("unavailable", "This FITS is no longer current or has expired.", 404)
            if str(entry.revision) != revision:
                raise ViewerError("stale", "The reduction changed. Reopen its final spectra.", 409)
            yield entry

    # Pin the opened file while releasing the reducer lock for FITS decoding.
    with current_product() as entry:
        filename = export_filename(entry)
        stream = entry.result.open("rb")

    @contextmanager
    def publish_guard():
        with current_product() as current:
            if not os.path.samestat(os.fstat(stream.fileno()), current.result.stat()):
                raise ViewerError("stale", "The FITS was replaced. Reopen its final spectra.", 409)
            yield

    with stream:
        admit(expected, [FileStorage(stream, filename)], publish_guard=publish_guard)
