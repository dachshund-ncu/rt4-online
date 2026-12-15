"""Run only SSDDR Online on loopback."""

import argparse
from pathlib import Path

from waitress import serve

from . import create_app


def main():
    parser = argparse.ArgumentParser(description="Run SSDDR Online on 127.0.0.1")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--astronomy-dir", type=Path, help="directory of explicit local IERS and DE430 resources")
    parser.add_argument("--bbcs", type=int, choices=range(1, 5), nargs=2, default=(3, 4), metavar=("LHC", "RHC"),
                        help="instance BBC defaults in LHC and RHC order")
    args = parser.parse_args()
    app = create_app(astronomy_dir=args.astronomy_dir, config={"SSDDR_BBC_DEFAULTS": args.bbcs})
    print(f"SSDDR Online is available at http://127.0.0.1:{args.port}/", flush=True)
    serve(app, host="127.0.0.1", port=args.port, threads=4, connection_limit=16,
          max_request_body_size=app.config["MAX_CONTENT_LENGTH"])


if __name__ == "__main__":
    main()
