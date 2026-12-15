"""Revision-checked HTTP operations and the lifetime of private workspaces."""

from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO
import json
from os import link
from pathlib import Path
import pickle
from secrets import compare_digest, token_hex
from shutil import copyfile, rmtree
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Lock, Timer
from time import monotonic
from weakref import finalize
from zipfile import ZipFile

from flask import jsonify, render_template, request, send_file, session, url_for
from ncu_salsa_rt4.calibration import InvalidCalibrationError
from werkzeug.utils import secure_filename

from . import DOWNLOAD_NAME, run_worker, stage
from .archive import MAX_ARCHIVE_BYTES, MAX_FITS_BYTES, MAX_REVIEW_BYTES, validate_archive
from .calibration_tables import (CalibrationCache, CalibrationDownloadError, DESKTOP_BANDS, DESKTOP_SHARES,
                                 TABLE_LIMIT, TableFiles, band_for, table_url)
from .workspace import ReviewError, Workspace, rest_frequency, transition


REVIEW_CAPACITY = 4
REVIEW_TTL = 15 * 60


@dataclass
class Review:
    identifier: str
    owner: str
    path: Path
    filename: str
    observing_mode: str
    automatic_calibration: bool
    deadline: float
    timer: Timer
    workspace: Workspace | None = None
    revision: int = 0
    download: str | None = None

    def payload(self):
        return {**self.outline(), **self.workspace.payload()}

    def outline(self):
        state = self.workspace
        meta = state.metadata if state else {}
        return dict(id=self.identifier, revision=self.revision, filename=self.filename,
                    observing_mode=self.observing_mode, prepared=state is not None,
                    source=meta.get("source"), utc=meta.get("utc"), mjd=meta.get("mjd"),
                    bbcs=meta.get("bbcs", []), pair_count=len(meta.get("pairs", ())),
                    selected_bbc={name: row.bbc for name, row in state.polarizations.items()} if state else {},
                    calibration_warnings={name: row.calibration_warning for name, row in state.polarizations.items()
                                          if row.calibration_warning is not None} if state else {},
                    stage=state.stage if state else None,
                    summary=bool(state and state.stage != "Export" and state.pol(state.stage).summary),
                    completed=bool(state and state.export_block is None),
                    export_current=self.download is not None,
                    automatic_calibration=state.automatic_calibration if state else self.automatic_calibration)


class Reviews:
    def __init__(self, directory, ttl, downloads):
        self.directory = directory
        self.ttl = ttl
        self.downloads = downloads
        self.entries = {}
        self.lock = Lock()

    def revoke_download(self, entry):
        if entry.download:
            self.downloads.expire(entry.download)
            entry.download = None

    def _remove(self, identifier):
        entry = self.entries.pop(identifier)
        entry.timer.cancel()
        self.revoke_download(entry)
        if entry.path.is_dir():
            rmtree(entry.path)

    def _expire(self, identifier):
        with self.lock:
            if identifier in self.entries:
                self._remove(identifier)

    def _purge(self):
        now = monotonic()
        for key, entry in tuple(self.entries.items()):
            if entry.deadline <= now:
                self._remove(key)

    def publish(self, directory, owner, filename, mode, calibration):
        identifier = token_hex(24)
        path = self.directory / f"review-{identifier}"
        with self.lock:
            self._purge()
            if len(self.entries) >= REVIEW_CAPACITY:
                return None
            directory.replace(path)
            timer = Timer(self.ttl, self._expire, args=(identifier,))
            timer.daemon = True
            entry = Review(identifier, owner, path, filename, mode, calibration, monotonic() + self.ttl, timer)
            self.entries[identifier] = entry
            timer.start()
            return entry.outline()

    def outlines(self, owner):
        with self.lock:
            self._purge()
            return [entry.outline() for entry in self.entries.values() if entry.owner == owner]

    @contextmanager
    def current(self, owner, identifier):
        with self.lock:
            entry = self.entries.get(identifier)
            if entry is None or entry.owner != owner:
                yield None
            elif entry.deadline <= monotonic():
                self._remove(identifier)
                yield None
            else:
                yield entry

    def commit(self, entry, workspace):
        if workspace != entry.workspace:
            if workspace.export_signature() != entry.workspace.export_signature():
                self.revoke_download(entry)
            entry.workspace = workspace
            entry.revision += 1


def failure(message, code, *, kind=None):
    return jsonify(error=message, kind=kind), code


def stale(entry):
    if entry is None:
        return failure("This observation has expired or been removed.", 409, kind="gone")
    current = dict(state=entry.payload()) if entry.workspace else dict(entry=entry.outline())
    return jsonify(error="The workspace changed. Review the current state before retrying.", kind="stale", **current), 409


def worker_error(directory, status, message):
    if status in (2, 3):
        return failure((directory / "error.txt").read_text(encoding="utf-8"), 422 if status == 2 else 503)
    return failure(message, 500)


def clone_snapshot(source, destination, names=("prepared.pickle", "native.npy", "cache.pickle")):
    for name in names:
        path = source / name
        if path.exists():
            try:
                link(path, destination / name)
            except OSError:
                copyfile(path, destination / name)


def request_data():
    request.max_content_length = 64 * 1024
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get("revision")) is not int:
        raise ReviewError("Send a JSON workspace request with its current revision.")
    return body


def register_review(app, root, active, astronomy_dir, downloads, defaults, view_worker):
    reviews = Reviews(root, app.config.get("SSDDR_REVIEW_TTL", REVIEW_TTL), downloads)
    calibration_cache = CalibrationCache(Path(app.config["SSDDR_CALIBRATION_CACHE_DIR"]).expanduser())
    if app.config["SSDDR_CALIBRATION_REFRESH"]:
        finalize(app, calibration_cache.start().set)

    def authorized():
        owner = session.get("owner")
        if owner is not None and compare_digest(owner.encode(), request.headers.get("X-CSRF-Token", "").encode()):
            return owner
        return None

    @app.get("/")
    def index():
        if "owner" not in session:
            session["owner"] = token_hex(32)
        owner = session["owner"]
        return render_template("review.html", csrf_token=owner, initial=reviews.outlines(owner))

    @app.post("/review")
    def review_add():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before adding archives.", 403)
        try:
            files = request.files.getlist("archive")
            if len(files) != 1 or len(request.files) != 1 or not files[0].filename:
                return failure("Send one RAW observation archive per request.", 400)
            modes = request.form.getlist("mode")
            policy = request.form.getlist("table_calibration")
            if request.form.keys() - {"mode", "table_calibration"} or modes not in (["frequency-switch"], ["on-off"]):
                return failure("Select Frequency-switch or On-off for the observation.", 400)
            if policy not in ([], ["off"], ["on"]):
                return failure("Select a valid calibration preference.", 400)
            if not active.acquire(blocking=False):
                return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
            try:
                with TemporaryDirectory(dir=root, prefix="job-") as temporary:
                    directory = Path(temporary) / "staged"
                    directory.mkdir()
                    raw = directory / "observation.tar.bz2"
                    with closing(files[0]) as archive:
                        filename = Path(archive.filename.replace("\\", "/")).name
                        if not filename.lower().endswith(".tar.bz2"):
                            return failure("Select a .tar.bz2 RAW archive.", 415)
                        stage(archive, raw, MAX_ARCHIVE_BYTES, "RAW archive")
                    validate_archive(raw)
                    entry = reviews.publish(directory, owner, filename, modes[0], policy != ["off"])
                    if entry is None:
                        return failure("Workspace storage is full. Remove an entry to add another archive.", 503)
                    return jsonify(entry=entry)
            finally:
                active.release()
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
                if entry.workspace:
                    return jsonify(state=entry.payload())
            if not active.acquire(blocking=False):
                return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
            try:
                return prepare_entry(owner, identifier, body)
            finally:
                active.release()
        except ReviewError as exc:
            return failure(str(exc), 422)
        except TimeoutExpired:
            return failure("Preparing the observation exceeded the time limit.", 504)
        except OSError:
            app.logger.exception("SSDDR Online could not prepare the observation")
            return failure("Workspace storage is unavailable. Check the server log.", 500)

    def prepare_entry(owner, identifier, body):
        with TemporaryDirectory(dir=root, prefix="job-") as temporary:
            directory = Path(temporary)
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != body["revision"]:
                    return stale(entry)
                if entry.workspace:
                    return jsonify(state=entry.payload())
                mode = body.get("mode", entry.observing_mode)
                enabled = body.get("automatic_calibration", entry.automatic_calibration)
                if mode not in ("frequency-switch", "on-off") or type(enabled) is not bool:
                    raise ReviewError("Select an observing mode and calibration preference.")
                clone_snapshot(entry.path, directory, ("observation.tar.bz2",))
            (directory / "mode.txt").write_text(mode, encoding="ascii")
            status = run_worker(directory, astronomy_dir, operation="prepare")
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != body["revision"]:
                    return stale(entry)
                if status:
                    return worker_error(directory, status, "Could not prepare the observation. Check the server log.")
                output = directory / "review"
                if sum(path.stat().st_size for path in output.iterdir()) > MAX_REVIEW_BYTES:
                    return failure("This observation exceeds the prepared workspace storage limit.", 413)
                metadata = json.loads((output / "metadata.json").read_bytes())
                metadata.update(filename=entry.filename, observing_mode=mode)
                workspace = Workspace.create(metadata, defaults)
                workspace.automatic_calibration = enabled
                output.replace(entry.path / "data")
                (entry.path / "observation.tar.bz2").unlink(missing_ok=True)
                entry.observing_mode = mode
                entry.workspace = workspace
                entry.revision += 1
                return jsonify(state=entry.payload())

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

    @app.post("/review/<identifier>/<operation>")
    def review_request(identifier, operation):
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before making changes.", 403)
        if operation not in ("command", "preview", "export", "scans"):
            return failure("Unknown workspace operation.", 404)
        try:
            body = request_data()
            revision = body["revision"]
            light = operation == "command" and body.get("parts") is None and body.get("action") in (
                "bbc", "reject", "index_pairing", "automatic_calibration",
            )
            if light:
                with reviews.current(owner, identifier) as entry:
                    if entry is None or entry.revision != revision:
                        return stale(entry)
                    if entry.workspace is None:
                        return failure("Open this observation before reviewing scans.", 409)
                    candidate = deepcopy(entry.workspace)
                    transition(candidate, body)
                    reviews.commit(entry, candidate)
                    return jsonify(state=entry.payload())
            if not active.acquire(blocking=False):
                return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
            try:
                return scientific_request(owner, identifier, operation, body)
            finally:
                active.release()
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
                band = band_for(frequency)
                if band is None:
                    return failure(f"No Desktop calibration table applies to {pol} at {frequency / 1000:g} GHz.",
                                   422, kind="calibration_coverage")
            # The public cache has its own lock. Network I/O leaves review operations available.
            try:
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
                    if action == "summary" and workspace.automatic_calibration and workspace.pol(pol).factor is None:
                        frequency = rest_frequency(workspace, pol)
                        band = band_for(frequency) if frequency is not None else None
                        if band not in workspace.tables and (tables := calibration_cache.available(band)) is not None:
                            workspace.tables[band] = tables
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
                    if entry.download and downloads.read(entry.download, owner) is not None:
                        return jsonify(state=entry.payload(), download=download_url(entry), filename=export_filename(entry))
                    if downloads.full():
                        return failure("Download storage is full. Wait for an earlier result to expire.", 503)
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
            with (directory / "request.pickle").open("xb") as target:
                pickle.dump((workspace, view, pol, index, parts), target, protocol=pickle.HIGHEST_PROTOCOL)
            status = view_worker.run(directory)
            with reviews.current(owner, identifier) as entry:
                if entry is None or entry.revision != revision:
                    return stale(entry)
                if status:
                    return worker_error(directory, status, "The scientific operation failed. Check the server log.")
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
                if operation == "export":
                    result = directory / DOWNLOAD_NAME
                    if not result.is_file() or not 0 < result.stat().st_size <= MAX_FITS_BYTES:
                        return failure("Reduction failed to produce a downloadable FITS.", 500)
                    entry.download = downloads.publish(result, owner)
                    return jsonify(state=entry.payload(), download=download_url(entry), filename=export_filename(entry))
                if parts is not None and operation == "preview":
                    return jsonify(revision=revision, plots=data)
                return jsonify(state=entry.payload(), plots=data)

    def download_url(entry):
        return url_for("review_download", identifier=entry.identifier, token=entry.download)

    def export_filename(entry):
        return f"{export_stem(entry)}.fits" if "mjd" in entry.workspace.metadata else DOWNLOAD_NAME

    def export_stem(entry):
        metadata = entry.workspace.metadata
        epoch = f"{metadata['mjd']:.4f}".replace(".", "")
        return secure_filename(f"{metadata['source']}_{epoch}")

    def fits_collection(owner):
        items = reviews.outlines(owner)
        return dict(total=len(items), ready=[dict(id=item["id"], revision=item["revision"])
                                            for item in items if item["completed"]])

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
        if not active.acquire(blocking=False):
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
                result = app.make_response(scientific_request(owner, item["id"], "export", {"revision": item["revision"]}))
                if result.status_code != 200:
                    return result
                ready[item["id"]] = (item["revision"], result.json["download"])

            payload = BytesIO()
            used = set()
            with ZipFile(payload, "w") as archive, reviews.lock:
                reviews._purge()
                for identifier, (revision, url) in ready.items():
                    entry = reviews.entries.get(identifier)
                    if (not entry or entry.owner != owner or entry.revision != revision or not entry.download
                            or entry.workspace.export_block or download_url(entry) != url):
                        return failure(changed, 409)
                    product = downloads.read(entry.download, owner)
                    if product is None:
                        return failure(changed, 409)
                    name = export_filename(entry)
                    suffix = 2
                    while name.casefold() in used:
                        name = f"{export_stem(entry)}-{suffix}.fits"
                        suffix += 1
                    used.add(name.casefold())
                    archive.writestr(name, product.getvalue())
            payload.seek(0)
            return send_file(payload, mimetype="application/zip", as_attachment=True, download_name="ssddr-fits.zip")
        except ReviewError as exc:
            return failure(str(exc), 422)
        except TimeoutExpired:
            return failure("Preparing the FITS collection exceeded the time limit.", 504)
        except OSError:
            app.logger.exception("SSDDR Online could not produce the FITS collection")
            return failure("Workspace storage is unavailable. Check the server log.", 500)
        finally:
            active.release()

    @app.get("/review/<identifier>/fits/<token>")
    def review_download(identifier, token):
        owner = session.get("owner")
        with reviews.current(owner, identifier) as entry:
            payload = downloads.read(token, owner) if entry and entry.download == token else None
            filename = export_filename(entry) if payload else None
        if payload is None:
            return failure("This FITS is no longer current or the download has expired.", 404)
        return send_file(payload, mimetype="application/fits", as_attachment=True, download_name=filename)
