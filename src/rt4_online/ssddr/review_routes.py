"""Revision-checked HTTP operations and the lifetime of private workspaces."""

from contextlib import closing, contextmanager, ExitStack
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import pickle
from secrets import compare_digest, token_hex
from shutil import rmtree
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Condition, Thread
from time import monotonic
from weakref import finalize
from zipfile import ZipFile

from flask import jsonify, render_template, request, send_file, session, url_for
from ncu_salsa_rt4.calibration import InvalidCalibrationError
from werkzeug.utils import secure_filename

from ..operations import events
from . import DOWNLOAD_NAME, run_worker, stage
from .archive import MAX_ARCHIVE_BYTES, MAX_FITS_BYTES, MAX_REVIEW_BYTES, validate_archive
from .batch import Batch
from .observing import MODES, DiscardRequired, change_mode
from .rest import check_preparation, requested_policy, saved_policy
from .segmentation import VERSION
from .calibration_tables import (CalibrationCache, CalibrationDownloadError, DESKTOP_BANDS, DESKTOP_SHARES,
                                 TABLE_LIMIT, X_RETIRED, TableFiles, band_for, is_x_band, table_url)
from .worker_process import BASELINE_REJECTED, clone_snapshot, worker_failure
from .workspace import ReviewError, Workspace, rest_frequency, transition
from .workspace_storage import MAX_FIRST_VIEW_BYTES, Reviews, Start


def failure(message, code, *, kind=None):
    return jsonify(error=message, kind=kind), code


def stale(entry):
    if entry is None:
        return failure("This observation has expired or been removed.", 409, kind="gone")
    current = dict(state=entry.payload()) if entry.metadata else dict(entry=entry.outline())
    return jsonify(error="The workspace changed. Review the current state before retrying.", kind="stale", **current), 409


def request_data():
    request.max_content_length = 64 * 1024
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get("revision")) is not int:
        raise ReviewError("Send a JSON workspace request with its current revision.")
    return body


def register_review(app, root, astronomy_dir, defaults, slots, *, viewer=None):
    reviews = Reviews(root, app.config["SSDDR_REVIEW_TTL"], max_entries=app.config["SSDDR_WORKSPACE_ENTRIES"],
                      workspace_bytes=app.config["SSDDR_WORKSPACE_BYTES"], global_bytes=app.config["SSDDR_GLOBAL_BYTES"])
    download_ttl = app.config["SSDDR_DOWNLOAD_TTL"]
    queue_capacity = app.config["SSDDR_QUEUE_CAPACITY"]
    runners = set()
    # Queue selection and nonblocking slot reservations share the publication
    # lock. Condition waits always drop it so the current owner can finish.
    available = Condition(reviews.lock)
    interactive_waiting = runner_waiting = False
    # Keep interactive requests serialized on the first slot. Extra slots only
    # run initial reductions for queued observations.
    active, interactive_worker = slots[0]
    finalize(app, reviews.close)
    calibration_cache = CalibrationCache(Path(app.config["SSDDR_CALIBRATION_CACHE_DIR"]).expanduser())
    if app.config["SSDDR_CALIBRATION_REFRESH"]:
        finalize(app, calibration_cache.start().set)

    def authorized():
        owner = session.get("owner")
        if owner is not None and compare_digest(owner.encode(), request.headers.get("X-CSRF-Token", "").encode()):
            return owner
        return None

    if viewer is not None:
        from ..handoff import open_product, source_product, stage_products

        @app.get("/review/products")
        def review_products():
            owner = authorized()
            if owner is None:
                return failure("Reload SSDDR Online before selecting results.", 403)
            with reviews.workspace(owner) as entries:
                return jsonify(products=[
                    dict(entry=entry.outline(), **reference) for entry in entries.values()
                    if (reference := product_reference(entry)) and entry.matches_download()
                ])

        @app.post("/review/viewer", defaults={"identifier": None})
        @app.post("/review/<identifier>/viewer")
        def review_viewer(identifier):
            owner = authorized()
            if owner is None:
                return failure("Reload SSDDR Online before opening a result.", 403)
            return open_product(viewer, reviews, owner, identifier, export_filename)

        @app.post("/review/source")
        def review_source():
            owner = authorized()
            if owner is None:
                return failure("Reload SSDDR Online and verify the source FITS again.", 403)
            return source_product(viewer, reviews, owner, product_reference, export_filename)

        @app.post("/review/archive")
        def review_archive():
            owner = authorized()
            if owner is None:
                return failure("Reload SSDDR Online before transferring results.", 403)
            return stage_products(viewer, reviews, owner, export_filename)

    @app.get("/")
    def index():
        if "owner" not in session:
            session["owner"] = token_hex(32)
        owner = session["owner"]
        imports = viewer.extensions.get("imports") if viewer is not None else None
        return render_template("review.html", csrf_token=owner, initial=reviews.outlines(owner),
                               archive_uploads=imports and imports.available(),
                               integrated=viewer is not None, defaults=defaults, factory_version=VERSION)

    @app.post("/review/uploads")
    def review_upload_activity():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before adding archives.", 403)
        # Waitress buffers the request before WSGI can reserve it.
        reviews.touch(owner)
        return jsonify(interval_ms=min(30_000, max(10, int(reviews.ttl * 1000 / 3))))

    @app.post("/review")
    def review_add():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before adding archives.", 403)
        try:
            # Reserve a private slot before parsing or staging an upload.
            with reviews.upload(owner) as admitted:
                if not admitted:
                    return failure("Workspace storage is full. Remove an entry to add another archive.", 507)
                files = request.files.getlist("archive")
                if len(files) != 1 or len(request.files) != 1 or not files[0].filename:
                    return failure("Send one RAW observation archive per request.", 400)
                modes = request.form.getlist("mode") or [app.config["SSDDR_MODE"]]
                policy = request.form.getlist("table_calibration")
                if request.form.keys() - {"mode", "table_calibration"} or len(modes) != 1 or modes[0] not in MODES:
                    return failure("Select Auto, FS or ON/OFF for the observation.", 400)
                if policy not in ([], ["off"], ["on"]):
                    return failure("Select a valid calibration preference.", 400)
                with TemporaryDirectory(dir=root, prefix="upload-") as temporary:
                    directory = Path(temporary) / "staged"
                    directory.mkdir()
                    raw = directory / "observation.tar.bz2"
                    with closing(files[0]) as archive:
                        filename = Path(archive.filename.replace("\\", "/")).name
                        if not filename.lower().endswith(".tar.bz2"):
                            return failure("Select a .tar.bz2 RAW archive.", 415)
                        stage(archive, raw, MAX_ARCHIVE_BYTES, "RAW archive")
                    validate_archive(raw)
                    return jsonify(entry=reviews.publish(directory, owner, filename, modes[0], policy != ["off"],
                                                         mode_override="mode" in request.form))
        except ReviewError as exc:
            return failure(str(exc), 422)
        except OSError:
            app.logger.exception("SSDDR Online could not stage the archive")
            return failure("Workspace storage is unavailable. Check the server log.", 500)

    @app.post("/review/<identifier>/open")
    def review_open(identifier):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before opening an archive.", 403)
        try:
            body = request_data()
            with reviews.current(owner, identifier) as entry:
                if entry is None:
                    return stale(entry)
                if entry.automatic and entry.automatic.status in ("queued", "running"):
                    return failure("Automatic reduction is in progress.", 409)
                if entry.metadata:
                    saved_policy(entry.metadata)
                    return jsonify(state=entry.payload())
                if entry.start is not None and entry.start.status in ("queued", "preparing"):
                    return jsonify(entry=entry.outline()), 202
                if entry.revision != body["revision"]:
                    return stale(entry)
                mode = body.get("mode", entry.observing_mode)
                enabled = body.get("automatic_calibration", entry.automatic_calibration)
                if mode not in MODES or type(enabled) is not bool:
                    raise ReviewError("Select an observing mode and calibration preference.")
                if queue_full():
                    return failure("The reduction queue is full. Start this observation later.", 429)
                previous = entry.start
                entry.start = Start(mode, requested_policy(body))
                reviews.pending[identifier] = entry
                try:
                    launch_runner()
                except RuntimeError:
                    reviews.pending.pop(identifier)
                    entry.start = previous
                    app.logger.exception("SSDDR Online could not start a reduction worker")
                    return failure("Could not start a reduction worker. Try again later.", 503)
                entry.invalidate_automatic()
                if "mode" in body:
                    entry.mode_override = True
                entry.observing_mode = mode
                entry.automatic_calibration = enabled
                return jsonify(entry=entry.outline()), 202
        except ReviewError as exc:
            return failure(str(exc), 422)

    @app.get("/review/<identifier>/open")
    def review_start_status(identifier):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before checking a reduction.", 403)
        with reviews.current(owner, identifier) as entry:
            if entry is None:
                return failure("This observation has expired or been removed.", 404, kind="gone")
            if entry.start is None:
                return jsonify(entry=entry.outline())
            if entry.start.error:
                message, code = entry.start.error
                return jsonify(error=message, entry=entry.outline()), code
            if entry.start.status != "ready":
                return jsonify(entry=entry.outline()), 202
            path = entry.path / "first-view.json"
            plots = json.loads(path.read_bytes()) if path.is_file() else None
            return jsonify(state=entry.payload(), plots=plots)

    def queue_full():
        # A batch reserves one requeue position for its entire lifetime.
        return len(reviews.pending) + sum(not b.done for b in reviews.batches.values()) >= queue_capacity

    @app.route("/review/automation", methods=["GET", "POST", "DELETE"])
    def review_automation():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before automatic reduction.", 403)
        with reviews.workspace(owner) as entries:
            batch = reviews.batches.get(owner)
            if request.method == "GET":
                since = max(0, request.args.get("since", 0, type=int))
                if batch and request.args.get("id") != batch.identifier:
                    since = 0
                return jsonify(batch=batch.payload(entries, since) if batch else None)
            request.max_content_length = 64 * 1024
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not 1 <= len(body["id"]) <= 64:
                return failure("Supply the automatic batch identifier.", 400)
            if request.method == "DELETE":
                if not batch or batch.identifier != body["id"]:
                    return failure("This batch is no longer current.", 409)
                batch.cancel()
                return jsonify(batch=batch.payload(entries))
            if batch and batch.identifier == body["id"]:
                return jsonify(batch=batch.payload(entries))
            if batch and not batch.done:
                return failure("An automatic reduction is already running in this workspace.", 409)
            if queue_full():
                return failure("The reduction queue is full. Try again later.", 429)
            try:
                new = Batch.create(owner, body, entries, defaults, calibration_cache)
            except ReviewError as exc:
                return failure(str(exc), 422)
            try:
                launch_runner(automatic=True)
            except RuntimeError:
                return failure("Could not start a reduction worker. Try again later.", 503)
            reviews.batches[owner] = new
            reviews.active[owner] += 1
            for item in new.members:
                entry = entries[item.identifier]
                entry.automatic = item
                entry.start = None
            return jsonify(batch=new.payload(entries)), 202

    def launch_runner(*, automatic=False):
        # A second configured slot lets the interactive worker stay available.
        first = int(automatic and len(slots) > 1)
        idle = [index for index in range(first, len(slots)) if index not in runners]
        if idle:
            index = next((item for item in idle if not slots[item][0].locked()), idle[0])
            runners.add(index)
            runner = Thread(target=run_starts, args=(index,), name=f"ssddr-reductions-{index + 1}", daemon=True)
            try:
                runner.start()
            except RuntimeError:
                runners.remove(index)
                raise

    def finish_batch(batch):
        batch.done = True
        batch.tables.clear()
        reviews._release(batch.owner)
        if not reviews.counts[batch.owner]:
            reviews.batches.pop(batch.owner, None)

    def next_job(index):
        if reviews.pending:
            _, entry = reviews.pending.popitem(last=False)
            entry.start.started_at = monotonic()
            entry.start.status = "preparing"
            reviews.active[entry.owner] += 1
            return entry, entry.start, None
        if index or len(slots) == 1:
            for batch in tuple(reviews.batches.values()):
                if batch.done or batch.current:
                    continue
                entry = batch.advance(reviews.entries)
                if entry:
                    return entry, None, batch
                finish_batch(batch)
        runners.remove(index)
        return None

    def needs_first_slot():
        return bool(reviews.pending) or (len(slots) == 1 and any(not b.done for b in reviews.batches.values()))

    def reserve_job(index):
        nonlocal runner_waiting
        with available:
            if index == 0 and needs_first_slot():
                # A request already waiting for an automatic candidate gets
                # the next turn. Later requests cannot starve this runner.
                runner_waiting = True
                try:
                    available.wait_for(lambda: not interactive_waiting and not active.locked())
                finally:
                    runner_waiting = False
            job = next_job(index)
            # One runner per index. Never reserve a worker for an empty poll.
            if job and not slots[index][0].acquire(blocking=False):
                raise RuntimeError("Reduction slot already reserved")
            return job

    def release_slot(slot):
        with available:
            slot.release()
            if slot is active:
                available.notify_all()

    def run_starts(index):
        slot_lock, view_worker = slots[index]
        while job := reserve_job(index):
            entry, start, batch = job
            with ExitStack() as reservation:
                reservation.callback(release_slot, slot_lock)
                began = monotonic()
                error = None
                try:
                    if batch:
                        error = batch.run(reviews, entry, view_worker, astronomy_dir, download_ttl)
                    else:
                        error = prepare_entry(entry, start, view_worker, reservation)
                except TimeoutExpired:
                    error = ("Reducing the observation exceeded the time limit.", 504)
                except ReviewError as exc:
                    error = (str(exc), 422)
                except Exception:
                    app.logger.exception("SSDDR Online could not prepare the observation")
                    error = ("Could not prepare the observation. Check the server log.", 500)
                finally:
                    reservation.close()
                    elapsed = monotonic() - began
                    events.info("SSDDR %s status=%d elapsed=%.3fs", "automation" if batch else "preparation",
                                error[1] if error else 200, elapsed)
                    with reviews.lock:
                        if batch:
                            item = batch.current
                            item.timings["total"] = elapsed
                            item.directory = None
                            if item.status == "running":
                                if error:
                                    item.status, item.error = "failed", error[0]
                                else:
                                    item.cancel()
                            batch.current = None
                            batch.queued = monotonic()
                            reviews.batches.move_to_end(entry.owner)
                            if batch.cursor == len(batch.members):
                                finish_batch(batch)
                        else:
                            if error is not None:
                                start.error, start.status = error, "failed"
                            reviews._release(entry.owner)

    def acquire_interactive():
        nonlocal interactive_waiting
        with available:
            # A queued start may be cancelled or taken by another worker
            # while the runner waits. An empty queue has no claim on the turn.
            if interactive_waiting or (runner_waiting and needs_first_slot()):
                return False
            if active.acquire(blocking=False):
                return True
            if not any(batch.current for batch in reviews.batches.values()):
                return False
            # At most one Waitress thread waits for a batch candidate.
            interactive_waiting = True
            try:
                return available.wait_for(lambda: active.acquire(blocking=False), timeout=2)
            finally:
                interactive_waiting = False
                available.notify_all()

    @contextmanager
    def preparation_directory():
        cleanup = ExitStack()
        directory = Path(cleanup.enter_context(TemporaryDirectory(dir=root, prefix="job-")))
        try:
            yield directory
        finally:
            # Only directory teardown is secondary. Keep the published result,
            # returned worker diagnostic or exception from the preparation body.
            try:
                cleanup.close()
            except OSError:
                app.logger.warning("SSDDR preparation cleanup failed for %s. Check workspace permissions "
                                   "and residual files after shutdown.", directory.name, exc_info=True)

    def prepare_entry(original, start, view_worker, reservation):
        with preparation_directory() as directory:
            with reviews.current(original.owner, original.identifier) as entry:
                if entry is not original or entry.start is not start:
                    return
                clone_snapshot(entry.path, directory, ("observation.tar.bz2",))
            (directory / "tuning.json").write_text(json.dumps(dict(mode=start.mode, rest_policy=start.rest_policy)))
            status = run_worker(directory, astronomy_dir, operation="prepare")
            if status:
                return worker_failure(directory, status, "Could not prepare the observation. Check the server log.")
            output = directory / "review"
            if sum(path.stat().st_size for path in output.iterdir()) > MAX_REVIEW_BYTES:
                return "This observation exceeds the prepared workspace storage limit.", 413
            metadata = json.loads((output / "metadata.json").read_bytes())
            check_preparation(metadata, start.rest_policy)
            metadata["filename"] = original.filename
            metadata.setdefault("observing_mode", start.mode)
            workspace = Workspace.create(metadata, defaults)
            first_view = directory / "view.json"
            if workspace.pol("LHC").bbc is not None:
                with reviews.current(original.owner, original.identifier) as entry:
                    if entry is not original or entry.start is not start:
                        return
                clone_snapshot(output, directory)
                status = run_view(view_worker, directory, workspace, "scan", "LHC", 0, ["scan"])
                if status:
                    return worker_failure(directory, status, "Could not draw the initial spectrum. Check the server log.")
                if first_view.stat().st_size > MAX_FIRST_VIEW_BYTES:
                    return "The initial spectrum exceeds the observation display limit.", 413
            with reviews.current(original.owner, original.identifier) as entry:
                if entry is not original or entry.start is not start:
                    return
                snapshot = entry.path / "data"
                initial = entry.path / "first-view.json"
                try:
                    output.replace(snapshot)
                    if first_view.is_file():
                        first_view.replace(initial)
                    # Preparation and the first scan are always in native units.
                    # Take the latest preference under the publication lock.
                    workspace.automatic_calibration = entry.automatic_calibration
                    entry.update(workspace)
                except Exception:
                    rmtree(snapshot, ignore_errors=True)
                    initial.unlink(missing_ok=True)
                    raise
                # No more worker calls. Return the slot before exposing the
                # prepared revision, even if temporary-file cleanup takes time.
                reservation.close()
                start.status = "ready"

    def run_view(view_worker, directory, workspace, view, pol, index, parts):
        with (directory / "request.pickle").open("xb") as target:
            pickle.dump((workspace, view, pol, index, parts), target, protocol=pickle.HIGHEST_PROTOCOL)
        return view_worker.run(directory)

    @app.delete("/review/<identifier>")
    def review_remove(identifier):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before removing an observation.", 403)
        try:
            revision = request_data()["revision"]
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                reviews._remove(identifier)
            return jsonify(removed=identifier)
        except ReviewError as exc:
            return failure(str(exc), 422)

    @app.post("/review/disable-calibration")
    def disable_calibration():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before changing calibration.", 403)
        try:
            return jsonify(entries=reviews.disable_calibration(owner))
        except (OSError, ReviewError):
            app.logger.exception("Could not disable calibration for the entire workspace")
            return failure("Some calibration settings could not be saved. Reload the workspace and retry.", 500)

    @app.post("/review/<identifier>/<operation>")
    def review_request(identifier, operation):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before making changes.", 403)
        if operation not in ("command", "preview", "export", "scans", "reset"):
            return failure("Unknown workspace operation.", 404)
        try:
            body = request_data()
            revision = body["revision"]
            light = operation == "command" and body.get("parts") is None and body.get("action") in (
                "mode_override", "bbc", "reject", "index_pairing", "automatic_calibration", "tsys_limit",
            )
            if light or operation == "reset":
                with reviews.current(owner, identifier) as entry:
                    if entry is None or entry.revision != revision:
                        return stale(entry)
                    if operation == "reset":
                        reviews.reset(entry)
                        return jsonify(entry=entry.outline())
                    if body["action"] == "mode_override":
                        if entry.metadata or (entry.start and entry.start.status in ("queued", "preparing")) or (
                                entry.automatic and entry.automatic.status in ("queued", "running")):
                            raise ReviewError("Change the observing mode in the open reduction.")
                        if body.get("mode") not in MODES:
                            raise ReviewError("Select Auto, FS or ON/OFF.")
                        entry.mode_override = body.get("inherit") is not True
                        entry.observing_mode = body["mode"] if entry.mode_override else "auto"
                        entry.revision += 1
                        return jsonify(entry=entry.outline())
                    if body["action"] == "automatic_calibration":
                        reviews.set_calibration(entry, body.get("enabled"))
                        if not entry.metadata:
                            return jsonify(entry=entry.outline())
                        return jsonify(state=entry.payload())
                    if entry.workspace is None:
                        return failure("Open this observation before reviewing scans.", 409)
                    candidate = deepcopy(entry.workspace)
                    transition(candidate, body)
                    reviews.commit(entry, candidate)
                    return jsonify(state=entry.payload())
            if not acquire_interactive():
                return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
            try:
                with reviews.hold(owner):
                    return scientific_request(owner, identifier, operation, body)
            finally:
                release_slot(active)
        except ReviewError as exc:
            return failure(str(exc), 422)
        except (OverflowError, RecursionError):
            return failure("The workspace request contains unsupported values.", 422)
        except TimeoutExpired:
            return failure("The scientific operation exceeded the time limit.", 504)
        except OSError:
            app.logger.exception("SSDDR Online could not process the workspace")
            return failure("Workspace storage is unavailable. Check the server log.", 500)

    @app.post("/review/<identifier>/calibration")
    def review_calibration(identifier):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before importing tables.", 403)
        request.max_content_length = 2 * TABLE_LIMIT + 16 * 1024
        request.max_form_parts = 4
        band = request.form.get("band")
        revision = request.form.get("revision", type=int)
        if band == "CALTAB_X":
            return failure(X_RETIRED, 422, kind="calibration_coverage")
        if band not in DESKTOP_BANDS or set(request.files) != {"lhc", "rhc"}:
            return failure("Choose a Desktop band and both calibration tables.", 400)
        if any(len(request.files.getlist(name)) != 1 for name in ("lhc", "rhc")):
            return failure("Choose one file per polarization.", 400)
        lhc, rhc = (request.files[name].stream.read(TABLE_LIMIT + 1) for name in ("lhc", "rhc"))
        if max(len(lhc), len(rhc)) > TABLE_LIMIT:
            return failure("Each calibration table must be at most 64 KiB.", 413)
        imported = TableFiles(band, lhc, rhc)
        try:
            imported.as_band()
        except ValueError as exc:
            return failure(str(exc), 422)
        with reviews.current(owner, identifier) as entry:
            if entry is None or entry.revision != revision:
                return stale(entry)
            if entry.workspace is None:
                return failure("Open this observation before loading calibration tables.", 409)
            candidate = deepcopy(entry.workspace)
            if all(is_x_band(info["rest_mhz"]) for info in candidate.metadata["bbcs"]):
                return failure(X_RETIRED, 422, kind="calibration_coverage")
            candidate.tables[band] = imported
            reviews.commit(entry, candidate)
            return jsonify(state=entry.payload())

    @app.post("/review/<identifier>/calibration/fetch")
    def review_fetch_calibration(identifier):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before retrieving calibration tables.", 403)
        try:
            body = request_data()
            revision, pol = body["revision"], body.get("pol")
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                if entry.workspace is None:
                    return failure("Open this observation before retrieving calibration tables.", 409)
                frequency = rest_frequency(entry.workspace, pol)
                if frequency is None:
                    raise ReviewError(f"Select the {pol} BBC before retrieving calibration tables.")
                if is_x_band(frequency):
                    return failure(X_RETIRED, 422, kind="calibration_coverage")
                band = band_for(frequency)
                if band is None:
                    return failure(f"No Desktop calibration table applies to {pol} at {frequency / 1000:g} GHz.",
                                   422, kind="calibration_coverage")
            # The public cache has its own lock. Network I/O leaves review operations available.
            try:
                with reviews.hold(owner):
                    tables, source = calibration_cache.acquire(band)
            except OSError as exc:
                app.logger.warning("SSDDR calibration cache could not store %s: %s", band, exc)
                return failure("Could not save the calibration tables to the configured cache.", 503, kind="calibration_storage")
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                candidate = deepcopy(entry.workspace)
                candidate.tables[band] = tables
                reviews.commit(entry, candidate)
                urls = dict(zip(("LHC", "RHC"), map(table_url, DESKTOP_SHARES[band]), strict=True))
                return jsonify(state=entry.payload(), band=band, source=source, urls=urls)
        except ReviewError as exc:
            return failure(str(exc), 422)
        except CalibrationDownloadError as exc:
            app.logger.warning("SSDDR calibration download failed: %s", exc)
            return failure(f"Could not download the {band} calibration tables from PIONIER Box. Try again.",
                           503, kind="calibration_download")
        except InvalidCalibrationError as exc:
            return failure(f"PIONIER Box returned an invalid calibration table. {exc}",
                           422, kind="calibration_invalid")

    def scientific_request(owner, identifier, operation, body):
        revision, pol = body["revision"], body.get("pol")
        parts = body.get("parts")
        if parts is not None and (not isinstance(parts, list) or not parts or
                                  any(part not in ("scan", "stack", "members") for part in parts)):
            raise ReviewError("Select scan, stack or pair members.")
        with TemporaryDirectory(dir=root, prefix="job-") as temporary:
            directory = Path(temporary)
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                workspace = entry.workspace
                if workspace is None:
                    return failure("Open this observation before requesting a scientific result.", 409)
                index = None
                if operation == "command":
                    workspace = deepcopy(workspace)
                    action = body.get("action")
                    if action == "observing_mode":
                        if entry.automatic and entry.automatic.status in ("queued", "running"):
                            raise ReviewError("Wait for automatic reduction to finish.")
                        try:
                            candidate = change_mode(workspace, body.get("mode"), body.get("discard") is True,
                                                    pending=body.get("pending") is True)
                        except DiscardRequired as exc:
                            return failure(str(exc), 409, kind="discard_mode")
                        if candidate is workspace:
                            entry.update(workspace)
                            entry.mode_override = True
                            return jsonify(state=entry.payload(), changed=False)
                        workspace = candidate
                        if workspace.pol("LHC").bbc is None:
                            reviews.commit(entry, workspace)
                            entry.mode_override = True
                            return jsonify(state=entry.payload())
                        pol, view, index, parts = "LHC", "scan", 0, ["scan"]
                    elif action == "summary" and workspace.automatic_calibration and workspace.pol(pol).factor is None:
                        frequency = rest_frequency(workspace, pol)
                        band = band_for(frequency) if frequency is not None else None
                        if band and band not in workspace.tables and (tables := calibration_cache.available(band)) is not None:
                            workspace.tables[band] = tables
                    if action != "observing_mode":
                        view, index = transition(workspace, body)
                    if action == "reject" and parts == ["stack"]:
                        view = "scan"
                    if view == "scan" and parts is not None:
                        required = "stack" if action in ("accept", "reject", "threshold_scan") else "scan"
                        if parts != [required]:
                            raise ReviewError("The scan command must verify its changed result.")
                        if required == "stack" and workspace.pol(pol).order == entry.workspace.pol(pol).order:
                            reviews.commit(entry, workspace)
                            return jsonify(state=entry.payload(), plots={})
                elif operation == "export":
                    if workspace.export_block:
                        raise ReviewError(workspace.export_block)
                    if entry.result.is_file():
                        return exported(entry, workspace)
                    view = "export"
                elif operation == "scans":
                    workspace.pol(pol)
                    view = "scans"
                else:
                    view = body.get("view")
                    if view == "scan":
                        index = workspace.pair_index(body.get("pair"))
                        workspace.pol(pol)
                    elif view == "final":
                        if not workspace.pol(pol).summary:
                            raise ReviewError("Open this polarization’s summary first.")
                    elif view != "combined":
                        raise ReviewError("Select a valid workspace preview.")
                if parts is not None and view != "scan":
                    raise ReviewError("Plot parts are available in scan review.")
                clone_snapshot(entry.path / "data", directory)
            status = run_view(interactive_worker, directory, workspace, view, pol, index, parts)
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                if status:
                    message, code = worker_failure(directory, status, "The scientific operation failed. Check the server log.")
                    return failure(message, code, kind="baseline_rejected" if status == BASELINE_REJECTED else None)
                if operation == "scans":
                    result = directory / "scans.json"
                    if not result.is_file() or not 0 < result.stat().st_size <= MAX_REVIEW_BYTES:
                        return failure("Could not produce scan JSON within the workspace limit.", 500)
                    return send_file(BytesIO(result.read_bytes()), mimetype="application/json", as_attachment=True,
                                     download_name=f"{export_stem(entry)}_scans.json")
                data = json.loads((directory / "view.json").read_bytes())
                cache = directory / "new-cache.pickle"
                snapshot = entry.path / "data"
                fixed_size = sum(path.stat().st_size for path in snapshot.iterdir() if path.name != "cache.pickle")
                if fixed_size + cache.stat().st_size <= MAX_REVIEW_BYTES:
                    cache.replace(snapshot / "cache.pickle")
                if operation == "command":
                    reviews.commit(entry, workspace)
                    if action == "observing_mode":
                        entry.mode_override = True
                if operation == "export":
                    result = directory / DOWNLOAD_NAME
                    if not result.is_file() or not 0 < result.stat().st_size <= MAX_FITS_BYTES:
                        return failure("Reduction failed to produce a downloadable FITS.", 500)
                    result.replace(entry.result)
                    return exported(entry, workspace)
                if parts is not None and operation == "preview":
                    return jsonify(revision=revision, plots=data)
                if viewer is not None and view == "combined":
                    return jsonify(state=entry.payload(), plots=data, product=product_reference(entry))
                return jsonify(state=entry.payload(), plots=data)

    def product_reference(entry):
        if entry.metadata.get("completed") and entry.downloadable(entry.download):
            remaining = min(entry.download_deadline, reviews.deadlines[entry.owner]) - monotonic()
            return dict(token=entry.download, remaining_ms=max(0, int(remaining * 1000)))

    def exported(entry, workspace):
        entry.download_token(download_ttl)
        response = dict(state=entry.payload(workspace), download=download_url(entry), filename=export_filename(entry))
        if viewer is not None:
            response["product"] = product_reference(entry)
        return jsonify(response)

    def download_url(entry):
        return url_for("review_download", identifier=entry.identifier, token=entry.download)

    def export_filename(entry):
        return f"{export_stem(entry)}.fits" if entry.metadata.get("mjd") is not None else DOWNLOAD_NAME

    def export_stem(entry):
        metadata = entry.metadata
        epoch = f"{metadata['mjd']:.4f}".replace(".", "")
        return secure_filename(f"{metadata['source']}_{epoch}")

    def fits_collection(owner):
        items = reviews.outlines(owner)
        return dict(total=len(items), ready=[dict(id=item["id"], revision=item["revision"])
                                            for item in items if item.get("completed")])

    @app.get("/review/fits.zip")
    def review_fits_collection():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before downloading FITS.", 403)
        return jsonify(fits_collection(owner))

    @app.post("/review/fits.zip")
    def review_download_all():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before downloading FITS.", 403)
        request.max_content_length = 64 * 1024
        if not acquire_interactive():
            return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
        try:
            collection = fits_collection(owner)
            changed = "The ready observations changed. Review the collection and try again."
            if request.is_json and request.get_json(silent=True) != collection:
                return failure(changed, 409)
            if not collection["ready"]:
                return failure("No observations are ready to export.", 409)
            ready = {}
            for item in collection["ready"]:
                with reviews.hold(owner):
                    result = app.make_response(scientific_request(owner, item["id"], "export", {"revision": item["revision"]}))
                if result.status_code != 200:
                    return result
                ready[item["id"]] = (item["revision"], result.json["download"])

            payload = TemporaryFile(dir=root)
            try:
                used = set()
                with ZipFile(payload, "w") as archive, reviews.lock:
                    reviews._purge()
                    for identifier, (revision, url) in ready.items():
                        entry = reviews.entries.get(identifier)
                        if (not entry or entry.owner != owner or entry.revision != revision or not entry.download
                                or not entry.metadata["completed"] or download_url(entry) != url or not entry.result.is_file()):
                            break
                        stem = export_stem(entry)
                        name = export_filename(entry)
                        suffix = 2
                        while name.casefold() in used:
                            name = f"{stem}-{suffix}.fits"
                            suffix += 1
                        used.add(name.casefold())
                        archive.write(entry.result, name)
                if len(used) != len(ready):
                    payload.close()
                    return failure(changed, 409)
                payload.seek(0)
                return send_file(payload, mimetype="application/zip", as_attachment=True, download_name="ssddr-fits.zip")
            except Exception:
                payload.close()
                raise
        except ReviewError as exc:
            return failure(str(exc), 422)
        except TimeoutExpired:
            return failure("Preparing the FITS collection exceeded the time limit.", 504)
        except OSError:
            app.logger.exception("SSDDR Online could not produce the FITS collection")
            return failure("Workspace storage is unavailable. Check the server log.", 500)
        finally:
            release_slot(active)

    @app.get("/review/<identifier>/fits/<token>")
    def review_download(identifier, token):
        owner = session.get("owner")
        with reviews.current(owner, identifier) as entry:
            payload = None
            if entry and entry.downloadable(token):
                filename = export_filename(entry)
                payload = entry.result.open("rb")
        if payload is None:
            return failure("This FITS is no longer current or the download has expired.", 404)
        return send_file(payload, mimetype="application/fits", as_attachment=True, download_name=filename)
