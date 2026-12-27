"""Operator-only preparation of the pinned SALSA worker's offline Astropy cache."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import fcntl
import filecmp
from http.client import HTTPException
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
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


@contextmanager
def publication(cache, *, writer=False):
    """Serialize only cache entry swaps against fresh worker initialization."""
    directory = cache / "download"
    if writer:
        directory.mkdir(exist_ok=True)
    if not directory.exists():
        yield
        return
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if writer else fcntl.LOCK_SH)
        if (cache / ".rt4-iers-pending").exists():
            raise Unavailable("Interrupted IERS publication. Inspect .rt4-iers-pending before RAW use.")
        yield
    finally:
        os.close(fd)


def diagnostics_record(diagnostics):
    return dict(ut1_mjd=diagnostics.ut1_mjd, polar_motion_mjd=diagnostics.polar_motion_mjd,
                predictive_start=diagnostics.ut1_predictive_start_mjd,
                max_age=diagnostics.iers_auto_max_age_days, expires=diagnostics.leap_seconds_expires,
                resources={name: "OK" for name in resources()})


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


def stage(stack, label, url):
    path = fetch(label, url)
    stack.callback(path.unlink, missing_ok=True)
    report(f"[OK] {label} received {path.stat().st_size} bytes")
    return path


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
    age = today - diagnostics.ut1_predictive_start_mjd
    policy = "no age limit" if limit is None else f"limit: {limit:g} days"
    report(f"IERS A prediction age: {age:.2f} days ({policy})")
    if today > diagnostics.ut1_mjd[1]:
        report("[WARN] IERS A coverage ends before today.", logging.WARNING)
    elif limit is not None and age > limit:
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


def protect_archive(cache, root):
    if (cache / "download" / "url").resolve().is_relative_to(root.resolve()):
        raise Unavailable("Choose an Astropy cache outside the FITS root.")


def describe(diagnostics):
    for label in resources():
        report(f"[OK] {label} cached")
    report(f"UT1 MJD {diagnostics.ut1_mjd[0]:.0f}–{diagnostics.ut1_mjd[1]:.0f}, "
           f"polar motion MJD {diagnostics.polar_motion_mjd[0]:.0f}–{diagnostics.polar_motion_mjd[1]:.0f}, "
           f"leap seconds expire {diagnostics.leap_seconds_expires}")
    check_staleness(diagnostics)
    report("[OK] SSDDR offline astronomy initialization verified")


def validate_candidate(paths, ends):
    try:
        candidate = verify(dict(zip(("iers_a", "iers_b"), paths, strict=True)))
    except AstronomyInitializationError as exc:
        raise Unavailable(f"{exc.resource} failed offline SALSA validation.") from exc
    for label, previous, current in zip(("IERS A (UT1)", "IERS B (polar motion)"), ends,
                                        (candidate.ut1_mjd[1], candidate.polar_motion_mjd[1]), strict=True):
        if current < previous:
            raise Unavailable(f"{label} coverage regressed from MJD {previous:g} to {current:g}.")
        report(f"[OK] {label} validated offline through MJD {current:g}")


def check_command(log):
    command = [sys.executable, "-I", "-B", "-m", __spec__.name]
    if log:
        command.extend(["--log", str(log)])
    return command


def fresh_check(log, *args):
    if subprocess.run([*check_command(log), *args]).returncode:
        raise Unavailable("Offline SALSA verification failed.")


def publish(url, path):
    target = Path(data.import_file_to_cache(url, str(path)))
    if not filecmp.cmp(target, path, shallow=False):
        raise OSError("Astropy cache content mismatch")


def update(root, log, result=None):
    cache = cache_location(False, root)
    protect_archive(cache, root)
    required = resources()
    tables = {label: required[label][1] for label in ("IERS A", "IERS B")}
    with cache_lock(cache), TemporaryDirectory() as scratch, ExitStack() as stack:
        pending = cache / ".rt4-iers-pending"
        if pending.exists():
            raise Unavailable("Interrupted IERS publication. Check .rt4-iers-pending.")
        report(f"[BEFORE] Astropy cache: {cache}")
        try:
            before = verify({})
        except AstronomyInitializationError as exc:
            raise Unavailable(f"{exc.resource} missing or invalid. Run ./start_archive.sh setup-astronomy.") from exc
        describe(before)
        cached = data.cache_contents()
        backups = {}
        for label, url in tables.items():
            backups[label] = Path(scratch) / label
            shutil.copyfile(cached[url], backups[label])
        staged = {label: stage(stack, label, url) for label, url in tables.items()}

        # SALSA installs process-global tables once, including the B merge for A.
        fresh_check(log, "--candidate", *map(str, staged.values()), "--ends",
                    str(before.ut1_mjd[1]), str(before.polar_motion_mjd[1]))
        stack.enter_context(publication(cache, writer=True))
        changed = [label for label in tables if not filecmp.cmp(staged[label], backups[label], shallow=False)]
        if changed:
            # Leave both pre-images behind if killed between the two Astropy imports.
            shutil.copytree(scratch, pending)
            for path in pending.iterdir():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
        attempted = []
        try:
            for label, url in tables.items():
                if filecmp.cmp(staged[label], backups[label], shallow=False):
                    report(f"[OK] {label} identical to cache")
                    continue
                # Astropy may have removed the old entry even if import raises.
                attempted.append(label)
                try:
                    publish(url, staged[label])
                except OSError as exc:
                    raise Unavailable(f"{label} cache write failed. Check permissions and free space.") from exc
                report(f"[OK] {label} changed and published")
            report("[AFTER] Checking published cache offline")
            fresh_check(log, *(["--result", str(result)] if result else []))
        except BaseException:
            failed = []
            for label in reversed(attempted):
                try:
                    url = tables[label]
                    previous = Path(cached[url])
                    if not previous.is_file() or not filecmp.cmp(previous, backups[label], shallow=False):
                        publish(url, backups[label])
                except Exception:
                    failed.append(label)
            if failed:
                raise Unavailable(f"Rollback failed for {', '.join(failed)}. Check disk and repair before RAW use.")
            if changed:
                shutil.rmtree(pending)
            if attempted:
                report("[ROLLBACK] Previous IERS tables restored.", logging.WARNING)
            raise
        if changed:
            shutil.rmtree(pending)
        if result:
            result.write_text(json.dumps(dict(json.loads(result.read_bytes()), changed=changed)))
        if attempted:
            report("[OK] IERS update verified. If SSDDR workers are running, save active sessions "
                   "and restart the pilot to reload the tables.")
        else:
            report("[OK] Both downloads identical. Cache unchanged.")


def prepare(repair, root, result=None):
    cache = cache_location(repair, root)
    report(f"Astropy cache: {cache}")
    required = resources()
    staged = {}
    with ExitStack() as stack:
        if repair:
            protect_archive(cache, root)
            stack.enter_context(cache_lock(cache))
            if (cache / ".rt4-iers-pending").exists():
                raise Unavailable("Interrupted IERS publication. Check .rt4-iers-pending.")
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
            staged[name] = stage(stack, label, url)

        if staged:
            stack.enter_context(publication(cache, writer=True))
        for label, (name, url) in required.items():
            if name in staged:
                try:
                    data.import_file_to_cache(url, str(staged[name]))
                except OSError as exc:
                    raise Unavailable(f"{label} cache write failed. Check permissions and free space.") from exc
        if staged:
            return True  # Recheck the published cache in a clean interpreter.
        describe(diagnostics)
        if result:
            result.write_text(json.dumps(diagnostics_record(diagnostics)))
        return False


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--repair", type=Path, metavar="ARCHIVE_ROOT")
    mode.add_argument("--update", type=Path, metavar="ARCHIVE_ROOT")
    mode.add_argument("--candidate", nargs=2, type=Path)
    parser.add_argument("--ends", nargs=2, type=float)
    mode.add_argument("--reader", action="store_true")
    parser.add_argument("--result", type=Path)
    parser.add_argument("--log", type=Path)
    args = parser.parse_args()
    if args.log:
        configure_log(args.log)
    else:
        events.addHandler(logging.NullHandler())
    started = monotonic()
    try:
        if args.update:
            update(args.update, args.log, args.result)
            return 0
        if args.candidate:
            validate_candidate(args.candidate, args.ends)
            return 0
        with ExitStack() as stack:
            if args.reader:
                stack.enter_context(publication(cache_location(False, None)))
            published = prepare(args.repair is not None, args.repair, args.result)
    except Unavailable as exc:
        if args.result:
            failed = getattr(exc.__cause__, "resource", None)
            args.result.write_text(json.dumps(dict(resources={
                label: "ERROR" if label == failed else "UNKNOWN" for label in resources()
            })))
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
        os.execv(sys.executable, check_command(args.log))
    return 0


if __name__ == "__main__":
    sys.exit(main())
