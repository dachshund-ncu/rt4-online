"""Private pilot diagnostics. Never serialize requests, science data or exception messages."""

from logging.handlers import RotatingFileHandler
import logging
import os
from pathlib import Path
from threading import Thread
import time
import traceback

from flask import g, request


events = logging.getLogger("rt4.pilot")
MAX_LOG_BYTES = 5 * 1024 * 1024


class PilotFormatter(logging.Formatter):
    converter = time.gmtime

    def format(self, record):
        # Framework errors can include URLs containing product references, filesystem
        # paths, calibration download links or user-controlled exception text.
        if record.name == events.name:
            message = record.getMessage()
        elif record.name.endswith(".calibration_tables"):
            message = "SSDDR calibration cache or download warning"
        elif record.name == "waitress.queue":
            message = "Waitress queue pressure"
        else:
            message = "Server diagnostic"
        if record.exc_info:
            kind, _, tb = record.exc_info
            frames = traceback.extract_tb(tb)[-6:]
            trace = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}" for frame in frames)
            message += f" exception={kind.__name__} at {trace}"
        timestamp = self.formatTime(record, "%Y-%m-%dT%H:%M:%SZ")
        return f"{timestamp} {record.levelname} {message}"


def log_handler(path):
    handler = RotatingFileHandler(path, maxBytes=MAX_LOG_BYTES, backupCount=4, encoding="utf-8")
    handler.setFormatter(PilotFormatter())
    return handler


def configure_log(path):
    logging.basicConfig(handlers=[log_handler(path)], level=logging.WARNING, force=True)
    events.setLevel(logging.INFO)


def capture_diagnostics():
    """Classify unstructured native and worker output without copying arbitrary payloads."""
    reader, writer = os.pipe()
    os.dup2(writer, 1)
    os.dup2(writer, 2)
    os.close(writer)

    def consume():
        with os.fdopen(reader, "rb") as stream:
            while line := stream.readline(4096):
                if b"RAW astronomy initialization" in line:
                    events.warning("SSDDR astronomy initialization failed. Check IERS and DE430.")
                elif b"RuntimeWarning:" in line:
                    events.warning("Scientific worker runtime warning")
                elif line.startswith(b"SSDDR Online:"):
                    events.warning("SSDDR worker rejected operation")

    Thread(target=consume, daemon=True, name="pilot-diagnostics").start()


def observe(app):
    @app.before_request
    def begin():
        g.operation_started = time.monotonic()

    @app.after_request
    def outcome(response):
        endpoint = request.endpoint
        if response.status_code >= 400 or endpoint in {
            "main.open_archive", "main.load_fits_file", "review_add", "review_viewer",
        }:
            # Only registered endpoint names, never the request path or route parameters.
            name = endpoint or "unmatched"
            if endpoint == "review_viewer":
                name = "handoff_single" if request.view_args.get("identifier") else "handoff_bulk"
            duration = time.monotonic() - g.operation_started
            events.info("operation=%s status=%d elapsed=%.3fs", name, response.status_code, duration)
        return response
