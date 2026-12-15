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

from flask import jsonify, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

from . import DOWNLOAD_NAME, run_worker, stage
from .archive import MAX_ARCHIVE_BYTES, MAX_FITS_BYTES, MAX_REVIEW_BYTES
from .calibration_tables import DESKTOP_BANDS, TABLE_LIMIT, TableFiles
from .workspace import ReviewError, Workspace, transition


REVIEW_CAPACITY = 4
REVIEW_TTL = 15 * 60


@dataclass
class Review:
    identifier: str
    path: Path
    workspace: Workspace
    deadline: float
    timer: Timer
    revision: int = 0
    download: str | None = None

    def payload(self):
        return dict(id=self.identifier, revision=self.revision, export_current=self.download is not None,
                    **self.workspace.payload())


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

    def _remove(self, owner):
        entry = self.entries.pop(owner)
        entry.timer.cancel()
        self.revoke_download(entry)
        if entry.path.is_dir():
            rmtree(entry.path)

    def _expire(self, owner, identifier):
        with self.lock:
            entry = self.entries.get(owner)
            if entry is not None and entry.identifier == identifier:
                self._remove(owner)

    def begin_replacement(self, owner):
        with self.lock:
            now = monotonic()
            for key, entry in tuple(self.entries.items()):
                if key == owner or entry.deadline <= now:
                    self._remove(key)
            return len(self.entries) < REVIEW_CAPACITY

    def publish(self, directory, owner, workspace):
        identifier = token_hex(24)
        path = self.directory / f"review-{identifier}"
        with self.lock:
            directory.replace(path)
            timer = Timer(self.ttl, self._expire, args=(owner, identifier))
            timer.daemon = True
            entry = Review(identifier, path, workspace, monotonic() + self.ttl, timer)
            self.entries[owner] = entry
            timer.start()
            return entry.payload()

    @contextmanager
    def current(self, owner, identifier=None):
        with self.lock:
            entry = self.entries.get(owner)
            if entry is None or (identifier is not None and entry.identifier != identifier):
                yield None
            elif entry.deadline <= monotonic():
                self._remove(owner)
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
        return failure("This observation has expired or been replaced. Open an archive to continue.", 409, kind="gone")
    return jsonify(error="The workspace changed. Review the current state before retrying.",
                   kind="stale", state=entry.payload()), 409


def worker_error(directory, status, message):
    if status in (2, 3):
        return failure((directory / "error.txt").read_text(encoding="utf-8"), 422 if status == 2 else 503)
    return failure(message, 500)


def clone_snapshot(source, destination):
    for name in ("prepared.pickle", "native.npy", "cache.pickle"):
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

    def authorized():
        owner = session.get("owner")
        if owner is not None and compare_digest(owner.encode(), request.headers.get("X-CSRF-Token", "").encode()):
            return owner
        return None

    @app.get("/")
    def index():
        if "owner" not in session:
            session["owner"] = token_hex(32)
        with reviews.current(session["owner"]) as entry:
            state = entry.payload() if entry else None
        return render_template("review.html", csrf_token=session["owner"], initial=state)

    @app.post("/review")
    def review_prepare():
        owner = authorized()
        if owner is None:
            return failure("Reload SSDDR Online before opening an archive.", 403)
        if not active.acquire(blocking=False):
            return failure("A scientific operation is running. Try again when it finishes.", 409, kind="busy")
        try:
            files = request.files.getlist("archive")
            if len(files) != 1 or len(request.files) != 1 or not files[0].filename:
                return failure("Select one RAW observation archive.", 400)
            modes = request.form.getlist("mode")
            policy = request.form.getlist("table_calibration")
            if request.form.keys() - {"mode", "table_calibration"} or modes not in (["frequency-switch"], ["on-off"]):
                return failure("Select Frequency-switch or On-off for the observation.", 400)
            if policy not in ([], ["off"], ["on"]):
                return failure("Select a valid calibration preference.", 400)
            with TemporaryDirectory(dir=root, prefix="job-") as temporary:
                directory = Path(temporary)
                with closing(files[0]) as archive:
                    if not archive.filename.lower().endswith(".tar.bz2"):
                        return failure("Select a .tar.bz2 RAW archive.", 415)
                    filename = Path(archive.filename.replace("\\", "/")).name
                    stage(archive, directory / "observation.tar.bz2", MAX_ARCHIVE_BYTES, "RAW archive")
                (directory / "mode.txt").write_text(modes[0], encoding="ascii")
                status = run_worker(directory, astronomy_dir, operation="prepare")
                if status:
                    return worker_error(directory, status, "Could not prepare the observation. Check the server log.")
                output = directory / "review"
                if sum(path.stat().st_size for path in output.iterdir()) > MAX_REVIEW_BYTES:
                    return failure("This observation exceeds the prepared workspace storage limit.", 413)
                metadata = json.loads((output / "metadata.json").read_bytes())
                metadata.update(filename=filename, observing_mode=modes[0])
                if not reviews.begin_replacement(owner):
                    return failure("Workspace storage is full. Wait for an earlier review to expire.", 503)
                workspace = Workspace.create(metadata, defaults)
                workspace.automatic_calibration = policy == ["on"]
                return jsonify(state=reviews.publish(output, owner, workspace))
        except ReviewError as exc:
            return failure(str(exc), 422)
        except TimeoutExpired:
            return failure("Preparing the observation exceeded the time limit.", 504)
        except OSError:
            app.logger.exception("SSDDR Online could not prepare the observation")
            return failure("Workspace storage is unavailable. Check the server log.", 500)
        finally:
            active.release()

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
            candidate = deepcopy(entry.workspace)
            candidate.tables[band] = imported
            reviews.commit(entry, candidate)
            return jsonify(state=entry.payload())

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
                index = None
                if operation == "command":
                    workspace = deepcopy(workspace)
                    view, index = transition(workspace, body)
                    action = body.get("action")
                    if action == "reject" and parts == ["stack"]:
                        view = "scan"
                    if view == "scan" and parts is not None:
                        required = "stack" if action in ("accept", "reject") else "scan"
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
                clone_snapshot(entry.path, directory)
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
                fixed_size = sum(path.stat().st_size for path in entry.path.iterdir() if path.name != "cache.pickle")
                if fixed_size + cache.stat().st_size <= MAX_REVIEW_BYTES:
                    cache.replace(entry.path / "cache.pickle")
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

    @app.get("/review/<identifier>/fits/<token>")
    def review_download(identifier, token):
        owner = session.get("owner")
        with reviews.current(owner, identifier) as entry:
            payload = downloads.read(token, owner) if entry and entry.download == token else None
            filename = export_filename(entry) if payload else None
        if payload is None:
            return failure("This FITS is no longer current or the download has expired.", 404)
        return send_file(payload, mimetype="application/fits", as_attachment=True, download_name=filename)
