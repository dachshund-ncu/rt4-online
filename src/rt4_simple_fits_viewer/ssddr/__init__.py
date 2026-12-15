"""Standalone local SSDDR Online application."""

from io import BytesIO
import os
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Timer
from time import monotonic

from flask import Flask, jsonify, request

from .archive import MAX_ARCHIVE_BYTES
from .worker_process import ViewWorker
from .workspace import ReviewError


DOWNLOAD_NAME = "reduced.fits"
DOWNLOAD_TTL = 15 * 60
DOWNLOAD_CAPACITY = 8
REDUCTION_TIMEOUT = 180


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


class Downloads:
    def __init__(self, directory, ttl):
        self.directory = directory
        self.ttl = ttl
        self.entries = {}
        self.lock = Lock()

    def full(self):
        with self.lock:
            return len(self.entries) >= DOWNLOAD_CAPACITY

    def publish(self, path, owner):
        identifier = token_hex(24)
        with self.lock:
            path.replace(self.directory / identifier)
            expiry = Timer(self.ttl, self.expire, args=(identifier,))
            expiry.daemon = True
            self.entries[identifier] = owner, monotonic() + self.ttl, expiry
            expiry.start()
        return identifier

    def _remove(self, identifier):
        entry = self.entries.pop(identifier, None)
        if entry is not None:
            entry[2].cancel()
            (self.directory / identifier).unlink(missing_ok=True)

    def expire(self, identifier):
        with self.lock:
            self._remove(identifier)

    def read(self, identifier, owner):
        with self.lock:
            entry = self.entries.get(identifier)
            if entry is None or entry[0] != owner:
                return None
            if entry[1] <= monotonic():
                self._remove(identifier)
                return None
            return BytesIO((self.directory / identifier).read_bytes())


def run_worker(directory, astronomy_dir, *, operation):
    command = [sys.executable, "-m", "rt4_simple_fits_viewer.ssddr.worker", operation]
    if astronomy_dir is not None:
        command.append(str(astronomy_dir))
    environment = dict(os.environ, TMPDIR=str(directory), TMP=str(directory), TEMP=str(directory))
    return subprocess.run(command, cwd=directory, env=environment, timeout=REDUCTION_TIMEOUT).returncode


def create_app(*, astronomy_dir=None, config=None):
    app = Flask(__name__)
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    app.config.from_mapping(
        SECRET_KEY=token_hex(32), SESSION_COOKIE_NAME="ssddr_online_session",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
        MAX_CONTENT_LENGTH=MAX_ARCHIVE_BYTES + 64 * 1024,
        MAX_FORM_MEMORY_SIZE=128 * 1024, MAX_FORM_PARTS=3,
        SSDDR_DOWNLOAD_TTL=DOWNLOAD_TTL, SSDDR_BBC_DEFAULTS=(3, 4),
        SSDDR_CALIBRATION_CACHE_DIR=cache_home / "ssddr-online" / "calibration",
        SSDDR_CALIBRATION_REFRESH=True,
    )
    if config:
        app.config.update(config)
    defaults = app.config["SSDDR_BBC_DEFAULTS"]
    if (not isinstance(defaults, (tuple, list)) or len(defaults) != 2 or
            any(type(slot) is not int or not 1 <= slot <= 4 for slot in defaults)):
        raise ValueError("SSDDR_BBC_DEFAULTS must contain two BBC slots from 1 to 4, in LHC and RHC order.")
    astronomy_dir = Path(astronomy_dir).resolve() if astronomy_dir is not None else None
    temp = TemporaryDirectory(prefix="ssddr-online-")
    root = Path(temp.name)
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

    register_review(app, root, Lock(), astronomy_dir, Downloads(root, app.config["SSDDR_DOWNLOAD_TTL"]),
                    tuple(defaults), ViewWorker(REDUCTION_TIMEOUT))
    return app
