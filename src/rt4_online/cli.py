import argparse
from contextlib import nullcontext
import logging
import os
import signal
import sys
import tarfile
from math import ceil
from pathlib import Path
import webbrowser
from threading import Timer
from rt4_online import create_app
from rt4_online.archive import DEFAULT_UPLOAD_FILES
from rt4_online.network import Listener
from rt4_online.operations import PilotFormatter, capture_diagnostics, configure_log, events
from waitress import serve
import glob

def resolve_fits_paths(patterns: list[str]) -> list[str]:
    """Rozwija wzorce glob i ścieżki do posortowanej listy istniejących plików."""
    resolved = []
    for pattern in patterns:
        matched = glob.glob(pattern, recursive=True)
        if matched:
            resolved.extend(matched)
        elif os.path.isfile(pattern):
            resolved.append(pattern)

    seen = set()
    unique_files = []
    for p in resolved:
        abs_p = os.path.abspath(p)
        if abs_p not in seen and os.path.isfile(abs_p):
            seen.add(abs_p)
            unique_files.append(abs_p)

    return sorted(unique_files)

def main():
    log = os.environ.pop("RT4_PILOT_LOG", None)
    if not log:
        return launch()
    configure_log(log)
    capture_diagnostics()
    events.info("Pilot startup revision=%s python=%s pid=%d",
                os.environ.pop("RT4_PILOT_REVISION", "unknown"), sys.version.split()[0], os.getpid())
    try:
        return launch(interval=int(os.environ.pop("RT4_PILOT_INTERVAL", "0")))
    except SystemExit as exc:
        if exc.code:
            events.error("Pilot exited with a startup or configuration error")
        raise
    except Exception:
        events.exception("Unexpected pilot failure")
        raise
    finally:
        events.info("Pilot shutdown")


def launch(*, interval=0):
    parser = argparse.ArgumentParser(
        description="RT4SV++ Online — RT4 spectral viewer and optional integrated RT4 Online server"
    )
    parser.add_argument(
        "fits_files",
        nargs="*",
        default=[],
        help=".fits files (eg. *.fits, data/*.fits)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--integrated", action="store_true",
                        help="Start on Archive with the viewer and SSDDR Online")
    parser.add_argument("--allow-network", action="store_true",
                        help="Allow a trusted network listener in integrated mode (no authentication or TLS)")
    parser.add_argument("--allowed-cidrs", help="Comma-separated direct client networks for --allow-network")
    parser.add_argument("--allowed-hosts", help="Comma-separated exact DNS names accepted by the integrated listener")
    parser.add_argument("--archive-root", help="Reduced FITS directory")
    parser.add_argument("--archive-manifest", help="Existing rt4-archive-pilot-v1 JSON manifest")
    parser.add_argument("--archive-approvals", help="Server-side rt4-archive-approvals-v1 JSON file")
    parser.add_argument("--allow-uploads", action="store_true",
                        help="Allow all admitted clients to import observations into writable live datasets")
    parser.add_argument("--allow-replacements", action="store_true",
                        help="Allow explicit versioned replacements with --allow-uploads")
    parser.add_argument("--archive-max-upload-files", default=DEFAULT_UPLOAD_FILES,
                        help="Maximum FITS files in one archive import (default %(default)s)")
    parser.add_argument("--allow-flag-writes", action="store_true",
                        help="Allow all admitted clients to publish live flags unless --flag-write-cidrs restricts them")
    parser.add_argument("--flag-write-cidrs", help="Optional additional network restriction for flag writes")
    parser.add_argument("--archive-index", help="Live index built by rt4-archive-refresh")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--archive-enable", action="append", metavar="ID",
                           help="Enable this stable dataset ID in live mode (repeatable)")
    selection.add_argument("--archive-enable-all", action="store_true",
                           help="Enable all eligible datasets in each live index generation")

    args = parser.parse_args()

    if args.allow_network and "--allow-network" not in sys.argv[1:]:
        parser.error("Spell out --allow-network to opt into trusted network access.")
    if args.allow_uploads and "--allow-uploads" not in sys.argv[1:]:
        parser.error("Spell out --allow-uploads to opt into persistent changes.")
    if args.allow_replacements and ("--allow-replacements" not in sys.argv[1:] or not args.allow_uploads):
        parser.error("Spell out --allow-replacements with --allow-uploads to enable replacements.")
    if args.allow_flag_writes and "--allow-flag-writes" not in sys.argv[1:]:
        parser.error("Spell out --allow-flag-writes to opt into persistent changes.")
    listener = None
    if args.integrated:
        if not callable(getattr(tarfile.TarInfo, "replace", None)):
            parser.error("SSDDR needs tarfile.TarInfo.replace. Run uv sync --locked --python 3.13.")
        if args.allow_network and args.fits_files:
            parser.error("Network mode cannot seed local FITS paths. Use the archive or browser upload.")
        try:
            listener = Listener.configure(args.host, args.port, args.allow_network, args.allowed_cidrs,
                                          args.allowed_hosts)
        except ValueError as exc:
            parser.error(str(exc))
        args.host = listener.host
        events.info("Integrated mode network=%s cidr_count=%d enable_all=%s",
                    args.allow_network, len(listener.networks), args.archive_enable_all)
        if args.allow_network:
            print("Trusted network mode: no authentication or encryption. A wildcard binds every interface.",
                  file=sys.stderr)
    elif args.allow_network or args.allowed_cidrs is not None or args.allowed_hosts is not None:
        parser.error("--allow-network, --allowed-cidrs and --allowed-hosts require --integrated.")

    fits_paths = resolve_fits_paths(args.fits_files) if args.fits_files else []

    if args.fits_files and not fits_paths:
        print(" Warning: did not find any FITS files")

    browser_host = f"[{args.host}]" if ":" in args.host else args.host
    if args.host in ("0.0.0.0", "::"):
        browser_host = "localhost"
    trusted_hosts = ["localhost", "127.0.0.1", "[::1]", browser_host]
    try:
        app = create_app(initial_fits=fits_paths, config={
            "INTEGRATED": args.integrated, "INTEGRATED_LISTENER": listener,
            "TRUSTED_HOSTS": trusted_hosts, "ARCHIVE_ROOT": args.archive_root,
            "ARCHIVE_ALLOW_UPLOADS": args.allow_uploads,
            "ARCHIVE_ALLOW_REPLACEMENTS": args.allow_replacements,
            "ARCHIVE_MAX_UPLOAD_FILES": args.archive_max_upload_files,
            "ARCHIVE_ALLOW_FLAG_WRITES": args.allow_flag_writes, "ARCHIVE_FLAG_WRITE_CIDRS": args.flag_write_cidrs,
            "ARCHIVE_MANIFEST": args.archive_manifest, "ARCHIVE_APPROVALS": args.archive_approvals,
            "ARCHIVE_INDEX": args.archive_index, "ARCHIVE_ENABLED": args.archive_enable,
            "ARCHIVE_ENABLE_ALL": args.archive_enable_all,
        })
    except ValueError as exc:
        parser.error(str(exc))
    if (args.allow_flag_writes or args.allow_uploads) and not events.hasHandlers():
        # Direct launches outside the managed pilot have no rotating log.
        handler = logging.StreamHandler()
        handler.setFormatter(PilotFormatter())
        events.addHandler(handler)
        events.setLevel(logging.INFO)
        events.propagate = False
    url = f"http://{browser_host}:{args.port}"

    if not args.no_browser:
        Timer(1.0, lambda: webbrowser.open(url)).start()

    print(f"Launching {'RT4 Online' if args.integrated else 'RT4SV++ Online'} at {url} ...")
    if fits_paths:
        print(f"Loaded {len(fits_paths)} fits files")

    max_body_size = app.config["MAX_CONTENT_LENGTH"]
    if max_body_size is None:
        # Waitress requires an integer and rejects sizes at or above it.
        # Allow every body size representable by a signed 64-bit file offset.
        max_body_size = 2 ** 63
    cpus = app.extensions["resources"].measure().cpus
    threads = min(8, max(1, ceil(cpus))) if cpus is not None else 2
    timer = nullcontext()
    if args.integrated:
        from .ssddr.cli import shutdown

        if interval and args.archive_index:
            from .pilot_refresh import scheduler
            timer = scheduler(Path(args.archive_root), Path(args.archive_index).parent, interval)

        previous_term = signal.signal(signal.SIGTERM, shutdown)
    try:
        events.info("Starting Waitress host=%s port=%d threads=%d", args.host, args.port, threads)
        with timer:
            # Keep reading while a request runs so Waitress can observe a disconnected client.
            serve(app=app, host=args.host, port=args.port, max_request_body_size=max_body_size,
                  threads=threads, channel_request_lookahead=1)
    finally:
        events.info("Stopping Waitress")
        if args.integrated:
            signal.signal(signal.SIGTERM, previous_term)
            if "imports" in app.extensions:
                app.extensions["imports"].close()
            app.extensions["ssddr"].extensions["ssddr_storage"].cleanup()


if __name__ == "__main__":
    main()
