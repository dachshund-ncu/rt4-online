"""HTTP boundary for the revision-scoped scientific API."""

from dataclasses import replace
from io import BytesIO
from ipaddress import ip_address
from math import isfinite
from secrets import compare_digest
from tempfile import TemporaryFile
from zipfile import ZipFile

from flask import Blueprint, current_app, jsonify, request, send_file, session, url_for
from ncu_salsa_rt4.time_series_analysis import MAX_FREQUENCIES
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.wsgi import wrap_file

from .. import rotation
from ..archive import ArchiveCollection, SOURCE, band_label
from ..archive_live import LiveArchive
from ..archive_pilot import dataset_id as archive_dataset_id
from ..archive_write import flag_scopes, save_flags, writable
from ..flags import ArchiveFlags
from ..datasets import ViewerError
from ..main.routes import check_mutation, current_revision, replace_revision
from ..operations import events
from .analysis import (average_estimate, averaged_spectrum, diagnostic_data, diagnostic_estimate, epoch_slice,
                       integrated_light_curve, integration_estimate, integration_model, physical_integration, velocity_average,
                       velocity_average_estimate)
from .profile_intervals import intervals, request_options
from .binary import ARRAY_MEDIA_TYPE, array_packet
from .exports import AmplitudeSelection, EXPORT_KINDS, export_estimate, scientific_export, validate_selection
from .native_export import native_zip, selection as native_selection
from .periodicity import defaults, fold_data, search_data, search_grid, trace_snapshot
from .services import (POLARIZATIONS, axis_conventions, circular_samples, light_curve_data, matrix_data, native_map_data, observation, physical_series,
                       physical_light_curve, spectrum_data)
from .units import observation_unit, unit_distribution

bp = Blueprint("api", __name__, url_prefix="/api/datasets/<dataset_id>/revisions/<revision>")
BASE = 256 * 1024


@bp.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.errorhandler(ViewerError)
def viewer_error(error):
    return jsonify(error={"code": error.code, "message": str(error),
                          "resources": getattr(error, "details", None)}), error.status


@bp.errorhandler(MemoryError)
def out_of_memory(_error):
    return viewer_error(ViewerError("operation_memory", "The server ran out of memory generating this result. "
                                   "Close a dataset or use a smaller scientific selection.", 503))


def owned_revision(dataset_id, revision):
    active = current_revision()
    if not active or active.dataset.id != dataset_id or active.revision != revision:
        raise ViewerError("dataset_not_found", "Dataset is no longer available in this workspace.", 404)
    return active


def owned_dataset(dataset_id, revision):
    return owned_revision(dataset_id, revision).dataset


class ReservedBody:
    """Hold an active operation until WSGI (or the Waitress channel) closes its body."""

    def __init__(self, stream, reservation):
        self.stream = stream
        self.reservation = reservation

    def read(self, size=-1):
        return self.stream.read(size)

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        return self.stream.seek(offset, whence)

    def tell(self):
        return self.stream.tell()

    def close(self):
        try:
            self.stream.close()
        finally:
            self.reservation.close()


def reserved_response(operation, memory, make_response):
    ticket = current_app.extensions["resources"].begin(operation, memory=memory)
    try:
        response = make_response(ticket)
        # Serialization and export scratch has gone out of scope. The body is
        # materialized in live usage and the ticket still tracks its lifetime.
        ticket.materialized()
        return response
    except BaseException:
        ticket.close()
        raise


def json_body(ticket, dataset_id, revision, data):
    response = jsonify(dataset_id=dataset_id, revision=revision, **data)
    body = ReservedBody(BytesIO(response.get_data()), ticket)
    response.response = wrap_file(request.environ, body)
    response.direct_passthrough = True
    return response


def science_response(dataset_id, revision, memory, produce):
    return reserved_response("science", memory,
                             lambda ticket: json_body(ticket, dataset_id, revision, produce()))


def binary_body(ticket, dataset_id, revision, kind, data):
    packet = array_packet(dataset_id, revision, kind, data)
    body = ReservedBody(packet, ticket)
    response = current_app.response_class(wrap_file(request.environ, body), mimetype=ARRAY_MEDIA_TYPE,
                                          direct_passthrough=True)
    response.content_length = packet.length
    return response


def array_response(dataset_id, revision, kind, binary_estimate, produce):
    return reserved_response("science", binary_estimate,
                             lambda ticket: binary_body(ticket, dataset_id, revision, kind, produce()))


def can_write_flags(flags):
    if not current_app.config["ARCHIVE_ALLOW_FLAG_WRITES"] or not flags.source:
        return False
    archive = current_app.extensions.get("archive")
    if not isinstance(archive, LiveArchive):
        return False
    try:
        peer = ip_address(request.remote_addr)
    except ValueError:
        return False
    networks = current_app.extensions["flag_networks"]
    if networks is not None and not any(peer in network for network in networks):
        return False
    return writable(archive.root, flags.source)


def check_flags_form(revision):
    if request.mimetype != "application/x-www-form-urlencoded":
        raise ViewerError("invalid_flags", "Expected a flag selection form.", 415)
    if check_mutation() != revision:
        raise ViewerError("stale_workspace", "Reload the workspace before changing flags.", 409)


def flag_summary(flags):
    parts = flags.source.members[0].path.parts if flags.source else ()
    return dict(count=len(flags.excluded), added=len(flags.excluded - flags.archived),
                restored=len(flags.archived - flags.excluded), writable=can_write_flags(flags),
                source=flags.source.source_label if flags.source else None,
                scopes=len(flag_scopes(flags.source)) if flags.source else 0,
                band=band_label(parts[1]) if len(parts) >= 3 else None)


@bp.post("/archive-flags/apply")
def apply_flags(dataset_id, revision):
    active = owned_revision(dataset_id, revision)
    check_flags_form(revision)
    flags = active.flags
    if not flags or not can_write_flags(flags):
        raise ViewerError("read_only", "Permanent flag writes are unavailable for this dataset or connection.", 403)
    if (set(request.form) != {"csrf", "revision", "confirm"} or request.form.getlist("confirm") != ["apply"]
            or flags.archived == flags.excluded):
        raise ViewerError("invalid_flags", "Confirm pending session changes in Flags before applying.", 400)
    archive = current_app.extensions["archive"]
    result = current_app.extensions["workspaces"].persist_flags(
        session["workspace"], active, lambda current: save_flags(archive, current))
    summary = flag_summary(result)
    events.info("operation=archive_flags_published client_ip=%s dataset_id=%s band=%s added=%d restored=%d total=%d",
                request.remote_addr, ",".join(archive_dataset_id(d.source_label, d.transition_label)
                                              for d in flags.source.datasets),
                summary["band"], len(flags.excluded - flags.archived), len(flags.archived - flags.excluded),
                summary["count"])
    return jsonify(summary)


@bp.route("/archive-flags", methods=["GET", "POST"], defaults={"local": False})
@bp.route("/session-flags", methods=["GET", "POST"], defaults={"local": True})
def archive_flags(dataset_id, revision, local):
    active = owned_revision(dataset_id, revision)
    flags = active.flags or ArchiveFlags.initial(active.dataset, set())
    if not local and flags.source is None:
        raise ViewerError("not_archive", "This workspace has no archive observations.", 404)
    original = flags.original
    count = len(original.observation_ids)
    if request.method == "POST":
        check_flags_form(revision)
        with current_app.extensions["resources"].begin("load", memory=BASE + count * 512):
            if "selected" in request.form:
                oid = request.form["selected"]
                active.dataset.observation_index(oid)
                edited = flags.edited(flags.excluded | {oid})
            else:
                edited = flags.edited(request.form.getlist("excluded"))
            dataset = edited.active_dataset()
            if edited.excluded.intersection(original.rotation_history):
                raise ViewerError("unsaved_rotation", "Save or undo rotations before excluding these observations.", 409)
            if isinstance(edited.source, ArchiveCollection):
                physical_series(dataset)
            result = replace_revision(revision, dataset, flags=edited, expected_entry=active)
        return jsonify(location=url_for("main.index"), revision=result.revision,
                       dataset_url=url_for("api.dataset", dataset_id=dataset_id, revision=result.revision),
                       **flag_summary(edited))

    def selection():
        return dict(**flag_summary(flags), unmatched=flags.unmatched, observations=[
            dict(observation(original, oid), unit_label=observation_unit(original.spectrum(oid)),
                 archived=oid in flags.archived, excluded=oid in flags.excluded)
            for oid in original.observation_ids
        ])

    return science_response(dataset_id, revision, BASE + count * 4096, selection)


@bp.get("")
def dataset(dataset_id, revision):
    active = owned_revision(dataset_id, revision)
    data = active.dataset
    source = active.flags.source if active.flags else None
    directory = source.datasets[0].location[0] if source else None
    links = {"dataset_id": dataset_id, "revision": revision}

    def manifest():
        observations = []
        for observation_id in data.observation_ids:
            details = observation(data, observation_id)
            details["spectrum_url"] = url_for("api.spectrum", observation_id=observation_id, **links)
            observations.append(details)
        return dict(observations=observations, rotation=rotation_status(data), **data.noise_provenance(),
                    unit_distribution=unit_distribution(data._spectra),
                    archive_source=directory if directory and SOURCE.fullmatch(directory) else None,
                    dynamic_url=url_for("api.dynamic_spectrum", **links),
                    light_curve_url=url_for("api.light_curve", **links),
                    velocity_average_url=url_for("api.average_velocity", **links),
                    periodicity_url=url_for("api.open_periodicity", **links),
                    average_url=url_for("api.average", **links),
                    diagnostics_url=url_for("api.diagnostics", **links),
                    integration_url=url_for("api.integration", **links),
                    export_urls={kind: url_for("api.export_data", kind=kind, **links)
                                 for kind in EXPORT_KINDS})

    label_bytes = sum(len(s.fits_original_fname) + len(s.isotime) + len(s.sourcename) for s in data._spectra)
    return science_response(dataset_id, revision, BASE + len(data.observation_ids) * 2048 + label_bytes * 32, manifest)


@bp.get("/observations/<observation_id>")
def spectrum(dataset_id, revision, observation_id):
    data = owned_dataset(dataset_id, revision)
    spectrum = data.spectrum(observation_id)
    width = len(spectrum.velocity_table)
    circular = request.args.get("transport") == "circular"

    def produce():
        result = spectrum_data(data, observation_id)
        return circular_samples(result, [spectrum]) if circular else result

    return array_response(dataset_id, revision, "spectrum", BASE + width * (3 if circular else 5) * 8, produce)


@bp.get("/native-table")
def native_table(dataset_id, revision):
    active = owned_revision(dataset_id, revision)
    data = active.dataset
    if any(len(values) != 1 for _, values in request.args.lists()):
        raise ViewerError("invalid_export", "Specify each export option once.", 400)
    start, stop, bounds = native_selection(data, request.args.to_dict())
    # Keep the reservation through iteration, including early disconnects and HEAD.
    memory = 2 * 1024 * 1024 + (stop - start) * 512
    ticket = current_app.extensions["resources"].begin("export", memory=memory)
    try:
        physical_series(data, start, stop)
        archived = active.flags.archived if active.flags else frozenset()
        body = native_zip(data, revision, start, stop, bounds, archived)
        response = current_app.response_class(body, mimetype="application/zip")
        response.headers.set("Content-Disposition", "attachment",
                             filename=f"dynamic_spectrum_epochs_{start + 1}_to_{stop}.zip")
        response.call_on_close(ticket.close)
        return response
    except BaseException:
        ticket.close()
        raise


@bp.get("/dynamic-spectrum")
def dynamic_spectrum(dataset_id, revision):
    data = owned_dataset(dataset_id, revision)
    pol = request.args.get("pol", "I")
    if pol not in POLARIZATIONS:
        raise ViewerError("invalid_polarization", "Choose I, V, LHC or RHC.", 400)
    width, epochs = data.max_channel_count, len(data.observation_ids)
    if request.args.get("layout") == "native":
        if request.args.get("transport") == "circular":
            return array_response(dataset_id, revision, "native-map",
                                  BASE + data.sample_count * 32 + epochs * 1024,
                                  lambda: native_map_data(data))
        return array_response(dataset_id, revision, "native-map",
                              BASE + data.sample_count * 24 + epochs * 512,
                              lambda: native_map_data(data, pol))
    # SALSA builds a double matrix. Allow a second buffer for narrowing Float32
    # inputs or changing byte order. Axis checks and the directory are lower order.
    return array_response(dataset_id, revision, "dynamic",
                          BASE + width * epochs * 16 + width * 64 + epochs * 512,
                          lambda: matrix_data(data, pol))


def curve_slice(data):
    if "first" in request.args or "last" in request.args:
        return epoch_slice(data, request.args.get("first"), request.args.get("last"))
    return 0, len(data.observation_ids)


@bp.get("/light-curve")
def light_curve(dataset_id, revision):
    data = owned_dataset(dataset_id, revision)
    velocity = request.args.get("velocity", type=float)
    if velocity is None:
        raise ViewerError("invalid_velocity", "Enter a finite velocity in km/s.", 400)
    epochs = len(data.observation_ids)
    if request.args.get("layout") == "native":
        start, stop = curve_slice(data)

        def produce():
            result = physical_light_curve(data, velocity, start, stop)
            if request.args.get("transport") == "circular":
                return circular_samples(result, data._spectra[start:stop])
            return result

        return array_response(dataset_id, revision, "physical-light", BASE + (stop - start) * 768, produce)
    # SALSA constructs typed columns and a table. Packing strided columns may copy them.
    axes = BASE + data.max_channel_count * 64
    return array_response(dataset_id, revision, "light", axes + epochs * 768,
                          lambda: light_curve_data(data, velocity))


def aggregate_response(dataset_id, revision, kind, estimate, produce):
    # A reduced value must use Stokes samples *before* reduction. Send only
    # the collected result, or all scalar results for switchable Diagnostics.
    pol = request.args.get("result_pol")
    if pol is not None and pol not in POLARIZATIONS:
        raise ViewerError("invalid_polarization", "Choose I, V, LHC or RHC.", 400)

    def selected():
        result = produce()
        if pol is not None:
            result["result_pol"] = pol
            result["amplitude"] = {pol: result["amplitude"][pol]}
        return result

    return array_response(dataset_id, revision, kind, estimate, selected)


@bp.get("/averaged-spectrum")
def average(dataset_id, revision):
    data = owned_dataset(dataset_id, revision)
    start, stop = epoch_slice(data, request.args.get("first"), request.args.get("last"))
    return aggregate_response(dataset_id, revision, "average",
                              BASE + average_estimate(data.max_channel_count, stop - start),
                              lambda: averaged_spectrum(data, start, stop))


@bp.get("/averaged-light-curve")
def average_velocity(dataset_id, revision):
    data = owned_dataset(dataset_id, revision)
    lower = request.args.get("velocity_min", type=float)
    upper = request.args.get("velocity_max", type=float)
    start, stop = curve_slice(data)
    estimate = BASE + velocity_average_estimate(data.max_channel_count, stop - start)
    return aggregate_response(dataset_id, revision, "velocity-average", estimate,
                              lambda: velocity_average(data, lower, upper, start, stop))


def mutation_revision(dataset_id, revision):
    active = owned_revision(dataset_id, revision)
    token = session.get("csrf")
    candidate = request.headers.get("X-CSRF-Token", "")
    if not token or not candidate.isascii() or not compare_digest(token, candidate):
        raise ViewerError("invalid_csrf", "Reload the viewer to restore the workspace session.", 403)
    return active


def periodicity_options(limit):
    configured = request.max_content_length
    request.max_content_length = limit if configured is None else min(configured, limit)
    try:
        options = request.get_json(silent=True)
    except RequestEntityTooLarge:
        raise ViewerError("invalid_periodicity", "The periodicity request exceeds the snapshot size limit.", 413) from None
    if not isinstance(options, dict):
        raise ViewerError("invalid_periodicity", "Send the periodicity request as a JSON object.", 400)
    return options


@bp.post("/periodicity")
def open_periodicity(dataset_id, revision):
    active = mutation_revision(dataset_id, revision)
    rows = len(active.dataset.observation_ids)
    body_limit = 8192 + rows * 384

    def open_snapshot(ticket):
        snapshot_id = active.periodicity.begin_snapshot()
        snapshot = trace_snapshot(active.dataset, periodicity_options(body_limit))
        suggestions = defaults(snapshot)
        active.periodicity.replace(snapshot_id, snapshot)
        return json_body(ticket, dataset_id, revision, {"snapshot_id": snapshot_id, "defaults": suggestions})

    return reserved_response("science", BASE + rows * 1536 + body_limit * 2, open_snapshot)


@bp.delete("/periodicity/<snapshot_id>")
def close_periodicity(dataset_id, revision, snapshot_id):
    active = mutation_revision(dataset_id, revision)
    active.periodicity.close(snapshot_id)
    return "", 204


@bp.post("/periodicity/<snapshot_id>/search")
def search_periodicity(dataset_id, revision, snapshot_id):
    active = mutation_revision(dataset_id, revision)
    # Preparation and a single trial axis precede the per-trial GLS allocation.
    row_memory = BASE + len(active.dataset.observation_ids) * 1536

    def compute(ticket):
        options = periodicity_options(4096)
        snapshot, search_id = active.periodicity.begin_search(snapshot_id)
        prepared, grid = search_grid(snapshot, options)
        ticket.resize(memory=row_memory + 1024 * 1024 + grid.count * 256)
        result = search_data(snapshot, prepared, grid, search_id, options)
        response = binary_body(ticket, dataset_id, revision, "periodicity-search", result)
        try:
            active.periodicity.publish(search_id, prepared)
        except BaseException:
            response.close()
            raise
        return response

    return reserved_response("science", row_memory + MAX_FREQUENCIES * 32, compute)


@bp.post("/periodicity/<snapshot_id>/fold")
def fold_periodicity(dataset_id, revision, snapshot_id):
    active = mutation_revision(dataset_id, revision)

    def compute():
        options = periodicity_options(4096)
        snapshot, prepared = active.periodicity.for_fold(snapshot_id, options.get("search_id"))
        return fold_data(snapshot, prepared, options)

    return array_response(dataset_id, revision, "periodicity-fold",
                          BASE + len(active.dataset.observation_ids) * 768, compute)


@bp.get("/diagnostics")
def diagnostics(dataset_id, revision):
    data = owned_dataset(dataset_id, revision)
    start, stop = epoch_slice(data, request.args.get("first"), request.args.get("last"))
    return array_response(dataset_id, revision, "diagnostics", BASE + diagnostic_estimate(stop - start),
                          lambda: diagnostic_data(data, start, stop))


@bp.delete("/integrated-light-curve/<job>")
def cancel_interval(dataset_id, revision, job):
    mutation_revision(dataset_id, revision).profile_jobs.cancel(job)
    return "", 204


@bp.get("/integrated-light-curve")
def integration(dataset_id, revision):
    active = owned_revision(dataset_id, revision)
    data = active.dataset
    start, stop = epoch_slice(data, request.args.get("first"), request.args.get("last"))
    model = integration_model(request.args)
    if "interval" in request.args:
        size, options = request_options(request.args, stop-start, data.max_channel_count)
        disconnected = request.environ.get("waitress.client_disconnected")

        def produce():
            with active.profile_jobs.batch(request.args.get("job")) as stopped:
                def cancelled():
                    return stopped.is_set() or (disconnected and disconnected())

                return intervals(data, start, stop, model=model, cancelled=cancelled, **options)

        return array_response(dataset_id, revision, "profile-interval", BASE + size, produce)
    audit = request.args.get("models") == "1"
    estimate = BASE + integration_estimate(data.max_channel_count, stop - start)
    if "velocity_min" in request.args or "velocity_max" in request.args:
        if "lower" in request.args or "upper" in request.args:
            raise ViewerError("invalid_integration", "Choose velocity bounds or reference channel bounds.", 400)
        lower = request.args.get("velocity_min", type=float)
        upper = request.args.get("velocity_max", type=float)
        profile = request.args.get("profile")
        if profile is not None and (profile not in POLARIZATIONS or request.args.get("result_pol", profile) != profile):
            raise ViewerError("invalid_polarization", "Choose one matching profile polarization.", 400)
        if request.args.get("profile_only") == "1":
            if profile is None or "result_pol" in request.args:
                raise ViewerError("invalid_integration", "Choose one profile polarization without a flux result.", 400)
            return array_response(dataset_id, revision, "physical-profile", estimate,
                                  lambda: physical_integration(data, start, stop, lower, upper,
                                                               profile=profile, include_flux=False))
        return aggregate_response(dataset_id, revision, "physical-integrated", estimate,
                                  lambda: physical_integration(data, start, stop, lower, upper, profile=profile, model=model, audit=audit))
    if "profile" in request.args or "profile_only" in request.args:
        raise ViewerError("invalid_integration", "Profile diagnostics require physical velocity bounds.", 400)
    lower = request.args.get("lower", type=int)
    upper = request.args.get("upper", type=int)
    return array_response(dataset_id, revision, "integrated", estimate,
                          lambda: integrated_light_curve(data, start, stop, lower, upper, model=model, audit=audit))


@bp.post("/exports/<kind>")
def export_data(dataset_id, revision, kind):
    dataset = owned_dataset(dataset_id, revision)
    request_memory = BASE + 24 * (request.content_length or 0)

    def download(ticket):
        options = request.get_json(silent=True)
        if not isinstance(options, dict):
            raise ViewerError("invalid_export", "Send the export options as JSON.", 400)
        selection, extension, separator, include_iso = (options.get("selection"), options.get("format"),
                                                       options.get("separator", ","), options.get("include_iso", False))
        ids = validate_selection(kind, selection, extension, separator, include_iso)
        # Fixed decimal formatting may expand finite doubles. One table is formatted
        # at a time; the final attachment/archive and its directory remain resident.
        ticket.resize(memory=request_memory + export_estimate(dataset, kind, ids))
        stream, name, mime = scientific_export(dataset, kind, selection, extension, separator, include_iso,
                                               model=integration_model(options))
        body = ReservedBody(stream, ticket)
        try:
            response = send_file(body, mimetype=mime, as_attachment=True, download_name=name, conditional=False)
            response.content_length = stream.getbuffer().nbytes
            response.headers["RT4-Dataset-Velocity-Axes"] = ",".join(axis_conventions(dataset._spectra))
            noise_sizes = {len(entry.velocities) if isinstance(entry, AmplitudeSelection) else len(entry)
                           for entry in ids} if kind == "physical-light" else None
            if kind != "tsys" and (noise_sizes is None or noise_sizes):
                common = kind in ("light", "spectrum-preview") or (
                    kind == "spectrum" and any(isinstance(entry, str) for entry in ids))
                native = kind not in ("light", "spectrum-preview") and (
                    kind != "spectrum" or any(not isinstance(entry, str) for entry in ids))
                policies = ([dataset.noise_provenance(salsa=size == 1) for size in sorted(noise_sizes)]
                            if kind == "physical-light" else [dataset.noise_provenance(common_width=common)])
                for header, key in (("RT4-Noise-Estimator", "noise_estimator"), ("RT4-Noise-Region-Policy", "noise_region_policy")):
                    response.headers[header] = ",".join(dict.fromkeys(policy[key] for policy in policies))
                response.headers["RT4-Noise-Window-Reference"] = (
                    "common_width,native_width" if common and native and policies[0]["noise_window_reference"] == "common_width"
                    else policies[0]["noise_window_reference"])
            return response
        except BaseException:
            body.close()
            raise

    return reserved_response("export", request_memory, download)


def rotation_status(data):
    dirty = [i for i, row in enumerate(data._spectra) if hasattr(row, "rotation")]
    # Ordinals are only a compact projection for this exact revision.
    undo = {data.observation_index(k): (v.channels, v.pol) for k, v in data.rotation_history.items()}
    return dict(dirty=dirty, undo=undo, count=len(undo),
                saved=[i for i, row in enumerate(data._spectra) if isinstance(row.rotation_template, bytes)],
                independent=[i for i in dirty if data._spectra[i].rotation.i is not None])


def rotation_patch(before, data, key, saved):
    row = data.spectrum(key)
    old = rotation.shifts(before.spectrum(key))
    new = rotation.shifts(row)
    width = len(row.i_tab)
    color = [data.desktop_noise(row, field) for field in rotation.FIELDS.values()]
    rms = [getattr(row, field) for field in rotation.RMS]

    def numbers(values):
        return [float(v) if isfinite(v) else None for v in values]

    return dict(index=data.observation_index(key), shifts=[0, 0] if saved else
                [(new.left - old.left) % width, (new.right - old.right) % width],
                mask=row.zeroed_edges if saved else 0, stokes=new.relative(width),
                color=numbers(color), rms=numbers(rms))


def rotation_request():
    request.max_content_length = min(request.max_content_length or 4096, 4096)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("action"), str):
        raise ViewerError("invalid_edit", "Specify a spectrum operation.", 400)
    action = body["action"]
    if action == "archive":
        # No public rotation write permission exists before RT4-065.
        raise ViewerError("read_only", "Archive rotation writes are disabled.", 403)
    fields = {"action"}
    if action == "undo":
        fields.add("observation_id")
        if not isinstance(body.get("observation_id"), str):
            raise ViewerError("invalid_target", "Select one observation to undo.", 400)
    elif action != "undo_all":
        fields.update(("first", "last"))
        if not all(isinstance(body.get(k), str) for k in ("first", "last")):
            raise ViewerError("invalid_range", "Select an observation or an explicit range.", 400)
    if action == "rotate":
        fields.update(("channels", "pol"))
        if (type(body.get("channels")) is not int or abs(body["channels"]) > 2**53 - 1
                or body.get("pol") not in (*POLARIZATIONS, "both")):
            raise ViewerError("invalid_rotation", "Select a polarization and a whole channel count.", 400)
    if action in ("save", "undo_all"):
        fields.add("confirm")
        if body.get("confirm") is not True:
            raise ViewerError("confirmation", "Confirm the requested operation.", 400)
    if set(body) != fields:
        raise ViewerError("invalid_edit", "Unexpected spectrum operation fields.", 400)
    return body


@bp.post("/rotation")
def rotate(dataset_id, revision):
    active = mutation_revision(dataset_id, revision)
    data = active.dataset
    body = rotation_request()
    action = body["action"]
    keys = rotation.selected(data, body)
    memory = BASE + len(data._spectra) * 512
    # Undo-all borrows the immutable base spectra. Reserve for patch metadata
    # and serialization without charging for another copy of every array.
    if action == "undo_all":
        memory += 4096 * len(keys)
    else:
        memory += sum(96 * len(data.spectrum(k).i_tab) for k in keys)
    writing = action in ("save", "export")
    scratch = 0
    if writing:
        keys = tuple(k for k in keys if hasattr(data.spectrum(k), "rotation")
                     or (action == "export" and isinstance(data.spectrum(k).rotation_template, bytes)))
        if not keys:
            raise ViewerError("empty_selection", "Select edited or saved spectra.")
        sizes = [rotation.template_size(data.spectrum(k)) for k in keys]
        memory += sum(sizes) + 2 * max(sizes)
        scratch = max(sizes) + (sum(sizes) if action == "export" and len(keys) > 1 else 0)
    try:
        with current_app.extensions["resources"].begin("export" if writing else "load", memory=memory, temp=scratch):
            if action == "export":
                return rotation_download(data, keys)
            if action == "save":
                saved = {k: rotation.product(data.spectrum(k)) for k in keys}
                # Saved rows start a new baseline. Other unsaved rows retain undo.
                history = {k: v for k, v in data.rotation_history.items() if k not in saved}
                candidate = rotation.update(data, saved, history)
            else:
                candidate, keys = rotation.edit(data, body)
            patches = [rotation_patch(data, candidate, key, action == "save") for key in keys]
            flags = active.flags
            if candidate is not data:
                if flags:
                    full = rotation.update(flags.original, {k: candidate.spectrum(k) for k in keys},
                                           candidate.rotation_history)
                    flags = replace(flags, original=full)
                active = replace_revision(revision, candidate, flags=flags, expected_entry=active)
            return jsonify(dataset_url=url_for("api.dataset", dataset_id=dataset_id, revision=active.revision),
                           revision=active.revision, patches=patches, rotation=rotation_status(candidate))
    except (OSError, ValueError, RuntimeError) as error:
        if isinstance(error, ViewerError):
            raise
        raise ViewerError("rotation_failed", "Could not verify or store the spectrum. Edits are unchanged.", 422) from error


def rotation_download(data, keys):
    if len(keys) == 1:
        saved = rotation.product(data.spectrum(keys[0]))
        return send_file(BytesIO(saved.rotation_template), mimetype="application/fits",
                         as_attachment=True, download_name="rotated.fits")
    output = TemporaryFile()
    try:
        with ZipFile(output, "w") as archive:
            for key in keys:
                saved = rotation.product(data.spectrum(key))
                archive.writestr(f"epoch-{data.observation_index(key)+1}.fits", saved.rotation_template)
        output.seek(0)
        return send_file(output, mimetype="application/zip", as_attachment=True, download_name="rotated.zip")
    except BaseException:
        output.close()
        raise
