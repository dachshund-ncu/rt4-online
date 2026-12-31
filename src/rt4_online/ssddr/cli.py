"""Run only SSDDR Online on loopback."""

import argparse
from pathlib import Path
import signal
import tempfile

from waitress import serve

from . import MAX_WORKERS, MODES, create_app


def main():
    parser = argparse.ArgumentParser(description="Run SSDDR Online on 127.0.0.1")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--astronomy-dir", type=Path, help="directory of explicit local IERS and DE430 resources")
    parser.add_argument("--calibration-cache-dir", type=Path, help="directory for persistent calibration table pairs")
    parser.add_argument("--mode", choices=MODES, default="auto", help="initial RAW observing mode")
    parser.add_argument("--bbcs", type=int, choices=range(1, 5), nargs=2, default=(3, 4), metavar=("LHC", "RHC"),
                        help="instance BBC defaults in LHC and RHC order")
    parser.add_argument("--workers", type=int, choices=range(1, MAX_WORKERS + 1), default=1,
                        help="concurrent reduction slots (default: 1)")
    args = parser.parse_args()
    config = {"SSDDR_MODE": args.mode, "SSDDR_BBC_DEFAULTS": args.bbcs, "SSDDR_WORKERS": args.workers}
    if args.calibration_cache_dir is not None:
        config["SSDDR_CALIBRATION_CACHE_DIR"] = args.calibration_cache_dir
    app = create_app(astronomy_dir=args.astronomy_dir, config=config)
    # Waitress uses tempfile for ingress and output spill files. Keep them on
    # the configured workspace filesystem in this standalone server process.
    storage = app.extensions["ssddr_storage"]
    previous_tempdir, tempfile.tempdir = tempfile.tempdir, storage.name
    previous_term = signal.signal(signal.SIGTERM, shutdown)
    try:
        print(f"SSDDR Online is available at http://127.0.0.1:{args.port}/", flush=True)
        serve(app, host="127.0.0.1", port=args.port, threads=8, connection_limit=128,
              inbuf_overflow=64 * 1024, outbuf_overflow=256 * 1024,
              max_request_body_size=app.config["MAX_CONTENT_LENGTH"])
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        tempfile.tempdir = previous_tempdir
        storage.cleanup()


def shutdown(_signal, _frame):
    raise SystemExit(0)


if __name__ == "__main__":
    main()
