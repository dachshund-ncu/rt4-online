"""Operator-only preparation of the pinned SALSA worker's offline Astropy cache."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import fcntl
from http.client import HTTPException
import logging
import os
from pathlib import Path
import signal
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from warnings import catch_warnings, simplefilter

from astropy.config.paths import get_cache_dir_path
from astropy.utils import data, iers
from ncu_salsa_rt4 import AstronomyInitializationError, initialize_astronomy
from ncu_salsa_rt4.astronomy import _DE430_URL

from .operations import configure_log, events


# These are the error labels, keyword arguments and exact cache keys used by
# initialize_astronomy in the pinned SALSA release. It merges UT1 with the same B.
def resources():
    return {
        "IERS A": ("iers_a", iers.conf.iers_auto_url),
        "IERS B": ("iers_b", iers.IERS_B_URL),
        "leap seconds": ("leap_seconds", iers.conf.iers_leap_second_auto_url),
        "DE430": ("de430", _DE430_URL),
    }


def report(message, level=logging.INFO):
    print(message, flush=True)
    events.log(level, message)


class Unavailable(Exception):
    """A safe, operator-facing diagnostic without arbitrary download error text."""


@contextmanager
def cache_lock(cache):
    # Different pilot state directories can share the same Astropy cache.
    cache.mkdir(parents=True, exist_ok=True)
    fd = os.open(cache, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Unavailable("Astropy cache setup already running. Retry after it finishes.") from None
        yield
    finally:
        os.close(fd)


def fetch(label, url):
    def expired(_signal, _frame):
        raise TimeoutError("Transfer deadline exceeded")

    if not data.conf.allow_internet:
        raise Unavailable(f"{label} needs a download. Astropy internet access is disabled.")
    for attempt in (1, 2):
        report(f"[DOWNLOAD] {label} (attempt {attempt}/2)")
        previous = signal.signal(signal.SIGALRM, expired)
        try:
            signal.alarm(600 if label == "DE430" else 90)
            # Never publish an unvalidated download over a cache entry.
            return Path(data.download_file(url, cache=False, show_progress=False, timeout=20))
        except (OSError, EOFError, HTTPException) as exc:
            detail = type(exc).__name__
            if isinstance(exc, HTTPError):
                detail = f"HTTP {exc.code}"
            elif isinstance(exc, URLError):
                detail = f"URL error ({type(exc.reason).__name__})"
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        if attempt == 1:
            report(f"[WARN] {label} transfer failed ({detail}). Retrying.", logging.WARNING)
            sleep(1)
    raise Unavailable(f"{label} download failed ({detail}). Check connectivity, TLS and temporary disk space.")


def verify(staged):
    # Even during setup only fetch() may use the network. A successful SALSA
    # initialization installs process-global tables, hence the separate process.
    with data.conf.set_temp("allow_internet", False), iers.conf.set_temp("auto_download", False):
        with catch_warnings():
            simplefilter("ignore", data.CacheMissingWarning)
            return initialize_astronomy(**staged)


def check_staleness(diagnostics):
    now = datetime.now(timezone.utc)
    today = now.timestamp() / 86400 + 40587
    limit = diagnostics.iers_auto_max_age_days
    if today > diagnostics.ut1_mjd[1]:
        report("[WARN] IERS A coverage ends before today.", logging.WARNING)
    elif limit is not None and today - diagnostics.ut1_predictive_start_mjd > limit:
        report("[WARN] IERS A predictions exceed Astropy's configured age limit.", logging.WARNING)
    if now.replace(tzinfo=None) >= datetime.fromisoformat(diagnostics.leap_seconds_expires):
        report(f"[WARN] Leap-second table expired {diagnostics.leap_seconds_expires} UTC.", logging.WARNING)


def cache_location(repair, root):
    # Astropy ignores a cache override whose base directory doesn't exist.
    # Avoid checking or populating a different cache on a fresh account.
    base = os.environ.get("ASTROPY_CACHE_DIR") or os.environ.get("XDG_CACHE_HOME")
    if base:
        directory = Path(base)
        if not directory.is_absolute():
            raise Unavailable("Use an absolute Astropy or XDG cache directory.")
        if not directory.exists() and repair:
            if directory.resolve().is_relative_to(root.resolve()):
                raise Unavailable("Choose an Astropy cache outside the FITS root.")
            directory.mkdir(parents=True, exist_ok=True)
        if not directory.is_dir():
            raise Unavailable("Configured cache directory missing or invalid. Check the path and run setup-astronomy.")
    return get_cache_dir_path(ensure_exists=False)


def prepare(repair, root):
    cache = cache_location(repair, root)
    print(f"Astropy cache: {cache}", flush=True)
    required = resources()
    staged = {}
    with ExitStack() as stack:
        if repair:
            if (cache / "download" / "url").resolve().is_relative_to(root.resolve()):
                raise Unavailable("Choose an Astropy cache outside the FITS root.")
            stack.enter_context(cache_lock(cache))
        # SALSA identifies the failing input. Retry with only that input
        # replaced, leaving the rest (including any valid kernel) untouched.
        while True:
            try:
                diagnostics = verify(staged)
                break
            except AstronomyInitializationError as exc:
                label = exc.resource
                if label not in required:
                    raise Unavailable(f"{label} initialization failed. Check the cache and locked environment.") from exc
                name, url = required[label]
                if not repair:
                    raise Unavailable(f"{label} missing or invalid. Run ./start_archive.sh setup-astronomy.") from exc
                if name in staged:
                    raise Unavailable(f"{label} download failed SALSA validation. Check the source and retry.") from exc
                if isinstance(exc.__cause__, OSError) and exc.__cause__.errno is not None:
                    raise Unavailable(f"{label} could not be read. Check cache permissions and disk health.") from exc
            path = fetch(label, url)
            stack.callback(path.unlink, missing_ok=True)
            staged[name] = path
            report(f"[OK] {label} received {path.stat().st_size} bytes")

        for label, (name, url) in required.items():
            if name in staged:
                try:
                    data.import_file_to_cache(url, str(staged[name]))
                except OSError as exc:
                    raise Unavailable(f"{label} cache write failed. Check permissions and free space.") from exc
        if staged:
            return True  # Recheck the published cache in a clean interpreter.
        for label in required:
            report(f"[OK] {label} cached")
        report(f"UT1 MJD {diagnostics.ut1_mjd[0]:.0f}–{diagnostics.ut1_mjd[1]:.0f}, "
               f"polar motion MJD {diagnostics.polar_motion_mjd[0]:.0f}–{diagnostics.polar_motion_mjd[1]:.0f}, "
               f"leap seconds expire {diagnostics.leap_seconds_expires}")
        check_staleness(diagnostics)
        report("[OK] SSDDR offline astronomy initialization verified")
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repair", type=Path, metavar="ARCHIVE_ROOT")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    if args.log:
        configure_log(args.log)
    else:
        events.addHandler(logging.NullHandler())
    started = monotonic()
    try:
        published = prepare(args.repair is not None, args.repair)
    except Unavailable as exc:
        report(f"[ERROR] {exc}", logging.ERROR)
        return 1
    except Exception as exc:
        report(f"[ERROR] Astronomy setup failed ({type(exc).__name__}). Check Astropy cache access and the locked environment.",
               logging.ERROR)
        events.exception("Astronomy initialization failed")
        return 1
    finally:
        events.info("Astronomy elapsed=%.3fs", monotonic() - started)
    if published:
        # SALSA remembers the first successful initialization per process.
        # Validate the actual cache with the worker's zero-argument call.
        command = [sys.executable, "-I", "-B", "-m", __spec__.name]
        if args.log:
            command.extend(["--log", str(args.log)])
        os.execv(sys.executable, command)
    return 0


if __name__ == "__main__":
    sys.exit(main())
