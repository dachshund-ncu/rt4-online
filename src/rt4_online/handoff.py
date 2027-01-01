"""Session-bound handoff of current SSDDR downloads to the viewer or archive staging."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
import os
from pathlib import Path
import re
from secrets import compare_digest
from time import monotonic

from flask import jsonify, request, session
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import RequestEntityTooLarge

from .api.services import physical_series
from .datasets import ViewerError
from .main.routes import admit, check_mutation, current_revision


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
    return selection_references(selected)


def selection_references(selected):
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


def checked_product(entries, selected, index, *, verify_file=True):
    identifier, revision, token = selected[index]
    entry = entries.get(identifier)
    label = f"Selection {index + 1}"
    if entry:
        label += f" ({entry.filename})"
    if not (entry and entry.metadata.get("completed") and entry.downloadable(token)):
        raise ViewerError("unavailable", f"{label} is no longer current or has expired. Review the selection.", 404)
    if str(entry.revision) != revision:
        raise ViewerError("stale", f"{label} changed. Reopen its final spectra.", 409)
    if verify_file and not entry.matches_download():
        raise ViewerError("stale", f"{label} was replaced. Reopen its final spectra.", 409)
    return entry, label


def admit_products(reviews, owner, selected, export_filename, expected, *, bulk):
    sources = []

    @contextmanager
    def publish_guard(dataset):
        if bulk:
            # The native viewer permits different grids across observations.
            # Use its actual decoded units, transition and frame checks.
            physical_series(dataset)
        with reviews.workspace(owner) as entries:
            for index, source in enumerate(sources):
                entry, label = checked_product(entries, selected, index)
                opened = os.fstat(source.stream.fileno())
                if not os.path.samestat(opened, entry.result.stat()):
                    raise ViewerError("stale", f"{label} was replaced. Reopen its final spectra.", 409)
            yield

    # Pin every file, release the reducer lock for decoding and recheck the
    # complete selection under one lock through viewer publication.
    with ExitStack() as stack:
        with reviews.workspace(owner) as entries:
            for index in range(len(selected)):
                # Preserve single-file decoder errors. Always verify file identity at publication.
                entry, label = checked_product(entries, selected, index, verify_file=bulk)
                try:
                    stream = stack.enter_context(entry.result.open("rb"))
                except OSError:
                    raise ViewerError("unavailable", f"{label} could not be opened.", 503) from None
                sources.append(FileStorage(stream, export_filename(entry)))
        admit(expected, sources, publish_guard=publish_guard, products=selected)


def source_product(viewer, reviews, owner, product_reference, export_filename):
    """Resolve the current viewer observation in the authenticated reducer workspace."""
    if request.mimetype != "application/x-www-form-urlencoded":
        return jsonify(error="Send the viewer observation and revision."), 415
    with viewer.request_context(request.environ.copy()):
        request.max_content_length = 4096
        try:
            if (set(request.form) != {"csrf", "revision", "observation"} or
                    any(len(request.form.getlist(k)) != 1 for k in request.form)):
                raise ViewerError("invalid_request", "Select one viewer observation.", 400)
            expected = check_mutation()
            with reviews.workspace(owner) as entries:
                active = current_revision()
                if not active or active.revision != expected:
                    raise ViewerError("stale", "Viewer changed. Reopen the source FITS from SSDDR.", 409)
                ref = active.source_products.get(request.form["observation"])
                if not ref or request.form["observation"] not in active.dataset.observation_ids:
                    raise ViewerError("unavailable", "No SSDDR source FITS for this observation.", 404)
                entry, _ = checked_product(entries, [ref], 0)
                reference = product_reference(entry)
                if not reference or not reference["remaining_ms"]:
                    raise ViewerError("unavailable", "Source FITS expired. Verify it again in SSDDR.", 404)
                return jsonify(state=entry.payload(), product=reference, filename=export_filename(entry))
        except ViewerError as exc:
            return jsonify(error=str(exc), kind=exc.code), exc.status
        except (OSError, ValueError):
            return jsonify(error="Source FITS unavailable. Verify it again in SSDDR."), 409


@dataclass(frozen=True)
class Product:
    path: Path
    name: str
    identity: os.stat_result
    provenance: dict
    current: Callable[[], bool]

    @contextmanager
    def open(self):
        with os.fdopen(os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if not os.path.samestat(self.identity, os.fstat(stream.fileno())):
                raise ViewerError("stale", "A product changed. Review the reductions and try again.", 409)
            yield stream


def transfer_products(imports, workspace, reviews, owner, selected, export_filename, action, generation):
    products = []
    started = monotonic()
    with reviews.workspace(owner) as entries:
        for index in range(len(selected)):
            entry, _ = checked_product(entries, selected, index)
            provenance = dict(calibration="Calibrated" if entry.metadata["calibrated"] else "Uncalibrated",
                              calibration_warnings=entry.metadata.get("calibration_warnings", {}))
            products.append(Product(entry.result, export_filename(entry), entry.download_stat, provenance,
                                    partial(reviews.product_current, owner, *selected[index])))
    elapsed = monotonic() - started

    @contextmanager
    def guard():
        nonlocal elapsed
        started = monotonic()
        with reviews.workspace(owner) as entries:
            for index, product in enumerate(products):
                entry, label = checked_product(entries, selected, index)
                if not os.path.samestat(product.identity, entry.download_stat):
                    raise ViewerError("stale", f"{label} changed. Review the selection.", 409)
            elapsed += monotonic() - started
            yield

    result = imports.transfer(workspace, products, guard, action, generation)
    return dict(result, reference_seconds=elapsed)


def stage_products(viewer, reviews, owner, export_filename):
    imports = viewer.extensions.get("imports")
    if imports is None:
        return jsonify(error="Archive ingestion is disabled."), 403
    if request.mimetype != "application/x-www-form-urlencoded":
        return jsonify(error="Send finalized product references only."), 415
    # The outer request authenticates the SSDDR session. Open the other signed
    # session without touching its active viewer revision.
    with viewer.request_context(request.environ.copy()):
        limit = 4096 + 160 * reviews.max_entries
        request.max_content_length = min(request.max_content_length or limit, limit)
        try:
            form = request.form
            workspace = session.get("workspace")
            if not workspace or not session.get("csrf") or not compare_digest(
                    session["csrf"].encode(), form.get("csrf", "").encode()):
                raise ViewerError("invalid_session", "Reload Archive to renew your session.", 403)
            action = form.get("action")
            selected = form.getlist("selection")
            fields = {"csrf", "action", "generation"}
            if (set(form) != fields | {"selection"} or any(len(form.getlist(k)) != 1 for k in fields)
                    or action not in ("new", "append", "replace") or not 1 <= len(selected) <= reviews.max_entries
                    or (action == "new") != (form["generation"] == "")):
                raise ViewerError("invalid_request", "Send one current selection and import decision.", 400)
            return jsonify(transfer_products(imports, workspace, reviews, owner, selection_references(selected),
                                             export_filename, action, form["generation"]))
        except ViewerError as exc:
            return jsonify(error=str(exc), kind=exc.code), exc.status
        except RequestEntityTooLarge:
            return jsonify(error="The product selection exceeds the request limit."), 413
        except (OSError, MemoryError, ValueError):
            return jsonify(error="Transfer failed. Check finalized downloads and archive storage, then retry."), 503
