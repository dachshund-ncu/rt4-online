"""Standalone local SSDDR Online application."""

import os
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Lock

from flask import Flask, Request, jsonify, request

from ..topbar import bp as topbar_bp
from .archive import MAX_ARCHIVE_BYTES
from .observing import MODES
from .worker_process import ViewWorker
from .workspace import ReviewError
from .workspace_storage import GLOBAL_BYTES, WORKSPACE_BYTES, WORKSPACE_ENTRIES, WORKSPACE_TTL


DOWNLOAD_NAME = "reduced.fits"
DOWNLOAD_TTL = 15 * 60
REDUCTION_TIMEOUT = 180
MAX_WORKERS = 4


def stage(upload, path, limit, label):
    with path.open("xb") as target:
        remaining = limit
        while chunk := upload.stream.read(min(64 * 1024, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise ReviewError(f"The {label} exceeds {limit // 1024**2} MiB.")
            target.write(chunk)
    if remaining == limit:
        raise ReviewError(f"The {label} is empty.")


def run_worker(directory, astronomy_dir, *, operation):
    command = [sys.executable, "-m", "rt4_online.ssddr.worker", operation]
    if astronomy_dir is not None:
        command.append(str(astronomy_dir))
    environment = dict(os.environ, TMPDIR=str(directory), TMP=str(directory), TEMP=str(directory))
    return subprocess.run(command, cwd=directory, env=environment, timeout=REDUCTION_TIMEOUT).returncode


def create_app(*, astronomy_dir=None, config=None, viewer=None):
    app = Flask(__name__)
    app.register_blueprint(topbar_bp)
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    state_home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    app.config.from_mapping(
        SECRET_KEY=token_hex(32), SESSION_COOKIE_NAME="ssddr_online_session",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        MAX_CONTENT_LENGTH=MAX_ARCHIVE_BYTES + 64 * 1024,
        MAX_FORM_MEMORY_SIZE=128 * 1024, MAX_FORM_PARTS=3,
        SSDDR_DOWNLOAD_TTL=DOWNLOAD_TTL, SSDDR_BBC_DEFAULTS=(3, 4),
        SSDDR_CALIBRATION_CACHE_DIR=cache_home / "ssddr-online" / "calibration",
        SSDDR_CALIBRATION_REFRESH=True,
        SSDDR_WORKSPACE_DIR=state_home / "ssddr-online" / "workspaces",
        SSDDR_WORKSPACE_ENTRIES=WORKSPACE_ENTRIES, SSDDR_WORKSPACE_BYTES=WORKSPACE_BYTES,
        SSDDR_GLOBAL_BYTES=GLOBAL_BYTES, SSDDR_REVIEW_TTL=WORKSPACE_TTL, SSDDR_QUEUE_CAPACITY=32,
        SSDDR_WORKERS=1, SSDDR_MODE="auto",
    )
    if config:
        app.config.update(config)
    if app.config["SSDDR_MODE"] not in MODES:
        raise ValueError("Select Auto, FS or ON/OFF.")
    defaults = app.config["SSDDR_BBC_DEFAULTS"]
    if (not isinstance(defaults, (tuple, list)) or len(defaults) != 2 or
            any(type(slot) is not int or not 1 <= slot <= 4 for slot in defaults)):
        raise ValueError("SSDDR_BBC_DEFAULTS must contain two BBC slots from 1 to 4, in LHC and RHC order.")
    workers = app.config["SSDDR_WORKERS"]
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"SSDDR_WORKERS must be an integer from 1 to {MAX_WORKERS}.")
    astronomy_dir = Path(astronomy_dir).resolve() if astronomy_dir is not None else None
    storage = Path(app.config["SSDDR_WORKSPACE_DIR"]).expanduser().resolve()
    storage.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = TemporaryDirectory(prefix="ssddr-online-", dir=storage)
    root = Path(temp.name)

    class DiskUploadRequest(Request):
        def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
            return TemporaryFile(dir=root)

    app.request_class = DiskUploadRequest
    app.extensions["ssddr_storage"] = temp

    @app.after_request
    def prevent_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def too_large(_error):
        if request.endpoint == "review_calibration":
            return jsonify(error="Upload one calibration table per polarization, at most 64 KiB each."), 413
        return jsonify(error="Upload one RAW archive up to 16 MiB, or submit a workspace request up to 64 KiB."), 413

    from .review_routes import register_review

    slots = tuple((Lock(), ViewWorker(REDUCTION_TIMEOUT)) for _ in range(workers))
    register_review(app, root, astronomy_dir, tuple(defaults), slots, viewer=viewer)
    return app
