"""Linux lifecycle for the repository-managed RT4 pilot."""

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
from http.client import HTTPConnection, HTTPException
import json
import os
import re
from pathlib import Path
import resource
import select
import signal
import socket
import stat
import subprocess
import sys
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic, sleep

import psutil

from . import pilot_refresh
from .archive import ArchiveConfigError, DEFAULT_UPLOAD_FILES, upload_file_limit
from .archive_live import refresh_lock, refresh_locked
from .network import Listener, flag_networks
from .operations import configure_log, events
from .transitions import load_registry, registry_path


DEFAULTS = {
    "RT4_ARCHIVE_ROOT": None,
    "RT4_ARCHIVE_STATE": "~/.local/state/rt4-pilot",
    "RT4_ARCHIVE_HOST": "127.0.0.1",
    "RT4_ARCHIVE_PORT": "8090",
    "RT4_ARCHIVE_REFRESH_INTERVAL": "3600",
    "RT4_ARCHIVE_ALLOW_NETWORK": "0",
    "RT4_ARCHIVE_ALLOWED_CIDRS": None,
    "RT4_ARCHIVE_ALLOW_UPLOADS": "0",
    "RT4_ARCHIVE_ALLOW_REPLACEMENTS": "0",
    "RT4_ARCHIVE_MAX_UPLOAD_FILES": str(DEFAULT_UPLOAD_FILES),
    "RT4_ARCHIVE_ALLOW_FLAG_WRITES": "0",
    "RT4_ARCHIVE_FLAG_WRITE_CIDRS": None,
    "RT4_ARCHIVE_ALLOWED_HOSTS": None,
}
READY_TIMEOUT = 60
ASTROPY_ENV = ("HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "ASTROPY_CACHE_DIR", "ASTROPY_CONFIG_DIR")


def configuration_error(exc, reason, field, source="file", line=None):
    """Keep the original exception type for pilot callers and legacy CLI error codes."""
    exc.archive_reason = reason
    exc.maintenance_field = field
    exc.archive_origin = (source, line)
    return exc


def configuration_file():
    # Report only fixed labels, including when falling back to a legacy file.
    for path, label in ((Path.cwd() / "configs/archive.conf", "configs/archive.conf"),
                        (Path.cwd() / "archive.conf", "archive.conf"),
                        (Path.home() / ".config/rt4-pilot/archive.conf", "~/.config/rt4-pilot/archive.conf")):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise configuration_error(exc, "ARCHIVE_READ", label)
        # Only absence permits fallback. Follow links but never open a FIFO or device.
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                raise configuration_error(ValueError(f"Expected a regular configuration file at {label}."),
                                          "ARCHIVE_FILE_TYPE", label)
            return path, path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise configuration_error(ValueError(f"Broken configuration link or missing target at {label}."),
                                      "ARCHIVE_TARGET", label) from exc
        except (OSError, UnicodeError) as exc:
            reason = "CONFIG_ENCODING" if isinstance(exc, UnicodeError) else "ARCHIVE_READ"
            raise configuration_error(ValueError(f"Cannot read configuration file {label}."),
                                      reason, label) from exc
    return None, ""


def configuration(*, quiet=False, origins=None):
    path, contents = configuration_file()
    return parse_configuration(path, contents, os.environ, quiet=quiet, origins=origins)


def parse_configuration(path, contents, environment, *, quiet=True, origins=None):
    values = DEFAULTS.copy()
    if origins is None:
        origins = {}
    origins.update(dict.fromkeys(DEFAULTS, ("default", None)))
    for number, line in enumerate(contents.split("\n"), 1):
        line = line.lstrip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        # Preserve trailing controls for hostname validation.
        if key != "RT4_ARCHIVE_ALLOWED_HOSTS":
            value = value.rstrip()
        if not sep or not key:
            reason = "ARCHIVE_SYNTAX"
        elif key not in DEFAULTS:
            reason = "ARCHIVE_UNKNOWN_KEY"
        elif not value:
            reason = "ARCHIVE_EMPTY"
        elif any(token in value for token in ("$(", "`", "\x00")):
            reason = "ARCHIVE_LITERAL"
        else:
            values[key] = value
            origins[key] = ("file", number)
            continue
        label = "configs/archive.conf" if path and Path(path).parts[-2:] == ("configs", "archive.conf") else "archive.conf"
        error = ValueError(f"Invalid RT4 setting on line {number} of {label}. Use literal KEY=value.")
        raise configuration_error(error, reason, key if key in DEFAULTS else label, line=number)
    overrides = [key for key in values if key in environment]
    for key in overrides:
        if not environment[key]:
            error = ValueError(f"Empty {key}. Set a value or unset it.")
            raise configuration_error(error, "ARCHIVE_EMPTY", key, "environment")
        values[key] = environment[key]
        origins[key] = ("environment", None)
    key = "RT4_ARCHIVE_MAX_UPLOAD_FILES"
    try:
        upload_file_limit(values[key])
    except ArchiveConfigError as exc:
        raise configuration_error(exc, "INVALID_UPLOAD_LIMIT", key, *origins[key])
    key = "RT4_ARCHIVE_REFRESH_INTERVAL"
    interval = values[key]
    if not interval.isascii() or not interval.isdecimal():
        error = ValueError("RT4_ARCHIVE_REFRESH_INTERVAL must be a nonnegative integer in seconds.")
        raise configuration_error(error, "INVALID_REFRESH_INTERVAL", key, *origins[key])
    if not quiet:
        print(f"Pilot configuration: {path or 'built-in defaults (no configuration file)'}", flush=True)
        if overrides:
            print(f"Environment overrides: {', '.join(overrides)}", flush=True)
    return values


def require_root(root, *, for_repair=False):
    if root is None:
        raise ValueError("Archive root is not configured.\n"
                         "If archive.conf is missing, create it under configs/.\n"
                         "    cp configs/archive.conf.example configs/archive.conf\n"
                         "Set RT4_ARCHIVE_ROOT to the directory containing your FITS archive.")
    # Cache repair only needs the path to keep writes outside the archive.
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError(f"Use an absolute RT4_ARCHIVE_ROOT without symlinks: {root}")
    if not for_repair and (not root.is_dir() or not os.access(root, os.R_OK | os.X_OK)):
        raise ValueError(f"Expected a readable, absolute FITS directory without symlinks for RT4_ARCHIVE_ROOT: {root}")


class PrivateFileError(ValueError):
    """Expose the failed invariant separately from the private path."""

    def __init__(self, reason, mode):
        super().__init__("Expected a private, operator-owned regular file (0600).")
        self.reason = reason
        self.mode = stat.S_IMODE(mode)


def private_file(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        reason = "FILE_SYMLINK"
    elif not stat.S_ISREG(info.st_mode):
        reason = "FILE_TYPE"
    elif info.st_uid != os.getuid():
        reason = "FILE_OWNER"
    elif info.st_nlink != 1:
        reason = "FILE_LINKS"
    elif info.st_mode & 0o077:
        reason = "FILE_MODE"
    else:
        return
    raise PrivateFileError(reason, info.st_mode)


STATE_FILES = ("operation.lock", "server.lock", "rt4fv.pid", "index.zip", "index.zip.flags-pending",
               "index.zip.refresh.lock", "index.zip.import-pending", "refresh.json")
STATE_LOGS = ("rt4fv.log", "refresh.log")


@contextmanager
def state_resource(label, kind):
    """Attach a controlled logical name, never a path from the exception."""
    try:
        yield
    except (ValueError, OSError) as exc:
        if label is not None:
            exc.state_resource = (label, kind)
        raise


def state_directory(path, root, *, create=True, location=None):
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("Use an absolute, non-symlink state directory outside the archive.")
    if root is not None and path.is_relative_to(root.resolve()):
        raise configuration_error(ValueError("Use an absolute, non-symlink state directory outside the archive."),
                                  "STATE_OVERLAP", "RT4_ARCHIVE_STATE", "default")
    with state_resource(location, "directory"):
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = path.stat()
        wrong_owner = info.st_uid != os.getuid()
        if wrong_owner or info.st_mode & 0o077:
            reason = "STATE_OWNER" if wrong_owner else "STATE_PERMISSIONS"
            error = ValueError("Use an operator-owned state directory with mode 0700.")
            error.mode = stat.S_IMODE(info.st_mode)
            raise configuration_error(error, reason, "RT4_ARCHIVE_STATE", "default")
    for child in path.iterdir():
        name = child.name
        if name in STATE_FILES:
            label = name
        elif name.startswith(STATE_LOGS):
            # Validate every matching prefix as before, but never echo arbitrary suffixes.
            log = next(prefix for prefix in STATE_LOGS if name.startswith(prefix))
            label = name if re.fullmatch(r"(?:\.[0-9]{1,4})?", name[len(log):]) else log + " (other rotation)"
        else:
            continue
        if location == "maintenance":
            label = "maintenance/" + label
        with state_resource(label if location else None, "file"):
            private_file(child)
    return path


@contextmanager
def lock(path):
    with path.open("ab") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"Pilot busy ({path.name}). Check status before retrying.") from None
        yield stream


def revision():
    try:
        return subprocess.check_output(["git", "rev-parse", "--short=12", "HEAD"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


class RefreshError(ValueError):
    """The failed attempt was logged and the next retry was scheduled."""


def failure_reason(exc):
    if isinstance(exc, BlockingIOError):
        return "Archive publication busy. Retry after the current transaction."
    if isinstance(exc, OSError):
        return f"{exc.strerror or type(exc).__name__}. Check mount, permissions and free space."
    if isinstance(exc, ArchiveConfigError):
        # Do not log filenames or arbitrary input in an operator diagnostic.
        if str(exc).startswith("File changed during refresh:"):
            return "Input changed during validation. Wait for transfers to finish."
        return str(exc).partition("\n")[0][:240]
    return f"{type(exc).__name__}. Check archive and index integrity."


def update(root, state, trigger="manual", *, interval=None, force_report=False, quiet=False):
    index = state / "index.zip"
    with refresh_lock(index):
        status = pilot_refresh.read_status(state)
        # Recheck after acquiring the lease. A manual completion may have moved the deadline.
        if interval and pilot_refresh.remaining(status, interval, monotonic()) > 0:
            return
        if trigger == "startup":
            status.pop("pid", None)
        configure_log(state / "refresh.log")
        start = monotonic()
        events.info("Refresh started trigger=%s revision=%s python=%s pid=%d",
                    trigger, revision(), sys.version.split()[0], os.getpid())
        if not quiet:
            print("Refreshing live index...", flush=True)
        stats = None
        status.update(index="unconfirmed", molecule="unverified", created=None, verified=None)
        from .molecule import invalidate, publish_report

        try:
            snapshot = {}
            stats = refresh_locked(root, index, snapshot)
            status["index"] = "published" if stats["published"] else "unchanged"
            events.info("Index %s. Verifying MOLECULE report.", status["index"])
            summary, seconds = publish_report(root, index, snapshot, stats, force=force_report)
            status.update({key: stats[key] for key in ("molecule", "created", "verified")})
            stats["molecule_seconds"] = round(seconds, 3)
            if not quiet:
                print(summary, flush=True)
            events.info("%s", summary)
        except Exception as exc:
            reason = failure_reason(exc)
            status["failure"] = f"{pilot_refresh.utc()} {trigger} {reason}"
            events.exception("Refresh failed trigger=%s elapsed=%.3fs reason=%s", trigger, monotonic() - start, reason)
            stage = "Index" if stats is None else f"Index {status['index']}. MOLECULE"
            raise RefreshError(f"{stage} refresh failed: {exc}. See {state / 'refresh.log'}") from exc
        except SystemExit:
            events.info("Refresh cancelled trigger=%s elapsed=%.3fs", trigger, monotonic() - start)
            raise
        else:
            status["success"] = pilot_refresh.utc()
            usage = resource.getrusage(resource.RUSAGE_SELF)
            summary = json.dumps(stats, sort_keys=True)
            events.info("Refresh complete trigger=%s elapsed=%.3fs cpu=%.3fs peak_kib=%d %s",
                        trigger, monotonic() - start, usage.ru_utime + usage.ru_stime, usage.ru_maxrss, summary)
            if not quiet:
                print(summary)
        finally:
            finished = monotonic()
            if trigger != "manual" or stats is not None:
                status["anchor"] = finished
            status.update(duration=round(finished - start, 3), trigger=trigger)
            try:
                if status["molecule"] == "unverified":
                    invalidate(state)
            finally:
                pilot_refresh.write_status(state, status)


def listener_for(values):
    if values["RT4_ARCHIVE_ALLOW_UPLOADS"] not in ("0", "1"):
        raise ValueError("RT4_ARCHIVE_ALLOW_UPLOADS must be 0 or 1.")
    replacements = values["RT4_ARCHIVE_ALLOW_REPLACEMENTS"]
    if replacements not in ("0", "1"):
        raise ValueError("RT4_ARCHIVE_ALLOW_REPLACEMENTS must be 0 or 1.")
    if replacements == "1" and values["RT4_ARCHIVE_ALLOW_UPLOADS"] != "1":
        raise ValueError("RT4_ARCHIVE_ALLOW_REPLACEMENTS requires RT4_ARCHIVE_ALLOW_UPLOADS=1.")
    writes = values["RT4_ARCHIVE_ALLOW_FLAG_WRITES"]
    if writes not in ("0", "1"):
        raise ValueError("RT4_ARCHIVE_ALLOW_FLAG_WRITES must be 0 or 1.")
    flag_networks(values["RT4_ARCHIVE_FLAG_WRITE_CIDRS"])
    flag = values["RT4_ARCHIVE_ALLOW_NETWORK"]
    if flag not in ("0", "1"):
        raise ValueError("RT4_ARCHIVE_ALLOW_NETWORK must be 0 or 1.")
    if not values["RT4_ARCHIVE_PORT"].isdecimal():
        raise ValueError("RT4_ARCHIVE_PORT must be a decimal port number.")
    return Listener.configure(values["RT4_ARCHIVE_HOST"], int(values["RT4_ARCHIVE_PORT"]),
                              flag == "1", values["RT4_ARCHIVE_ALLOWED_CIDRS"], values["RT4_ARCHIVE_ALLOWED_HOSTS"])


def check_port(listener, previous=None):
    family = socket.AF_INET6 if ":" in listener.host else socket.AF_INET
    port = listener.port
    if previous and previous["port"] == port:
        if previous["host"] == listener.host:
            return
        # A wildcard overlaps the old IPv4 listener. When widening the bind,
        # another interface may already have its own listener on this port.
        if listener.host == "0.0.0.0" and ":" not in previous["host"]:
            if any(item.status == psutil.CONN_LISTEN and item.laddr.port == port
                   and item.laddr.ip != previous["host"] for item in psutil.net_connections(kind="tcp4")):
                raise ValueError(f"Cannot bind {listener.host}:{port}: another interface is already listening.")
            return
        if previous["host"] == "0.0.0.0" and family == socket.AF_INET:
            # Check the new address now, then the exact port after stop.
            port = 0
    with socket.socket(family) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((listener.host, port))
        except OSError as exc:
            raise ValueError(f"Cannot bind {listener.host}:{listener.port}: {exc.strerror}") from exc


def running(state):
    """Match the process, its start time, argv and inherited server lock, never a port owner."""
    try:
        record = json.loads((state / "rt4fv.pid").read_text())
        pid = record["pid"]
        process = psutil.Process(pid)
        if (process.uids().effective == os.getuid() and process.create_time() == record["birth"]
                and process.cmdline() == record["argv"]
                and "--integrated" in record["argv"] and str(state / "index.zip") in record["argv"]
                and (state / "server.lock").samefile(f"/proc/{pid}/fd/{int(record['lock_fd'])}")):
            return record
    except (OSError, OverflowError, ValueError, TypeError, KeyError, psutil.Error):
        pass
    return None


def stop(state, record):
    if record is None:
        raise ValueError("No verified managed pilot. No signal sent.")
    # Pin the kernel process before the final identity check to prevent PID reuse races.
    fd = os.pidfd_open(record["pid"])
    try:
        if running(state) != record:
            raise ValueError("Pilot identity changed. No signal sent.")
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        if not poll.poll(15000):
            raise ValueError("Pilot did not stop in 15 seconds. No forced kill.")
    finally:
        os.close(fd)
    (state / "rt4fv.pid").unlink(missing_ok=True)
    print("Pilot stopped.")


def ready(record):
    # A per-read socket timeout alone allows an indefinitely trickling response.
    # The lifecycle controller is a single-threaded Linux CLI.
    def expired(_signal, _frame):
        raise TimeoutError

    connection = HTTPConnection(record["probe"], record["port"], timeout=2)
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(3)
    try:
        connection.request("GET", "/")
        response = connection.getresponse()
        html = response.read(32768)
        if response.status != 200 or not all(marker in html for marker in (
                b'id="applications"', b'href="#archive" aria-current="page"', b'id="viewer-frame"',
                b'id="ssddr-frame"', b'id="archive"', b'data-live')):
            return False
        return any(item.status == psutil.CONN_LISTEN and item.laddr.ip == record["host"]
                   and item.laddr.port == record["port"]
                   for item in psutil.Process(record["pid"]).net_connections(kind="tcp"))
    except (OSError, HTTPException, psutil.Error):
        return False
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        connection.close()


def report(record, state):
    print(f"Archive ready on {record['host']} port {record['port']} (PID {record['pid']})")
    print(f"Index: {state / 'index.zip'}\nLogs: {state / 'rt4fv.log'} and {state / 'refresh.log'}", flush=True)


def astronomy(record=None, *, repair_root=None, state=None, update_tables=False, update_leaps=False, result=None,
              verbose=False):
    command = [sys.executable, "-I", "-B", "-m", "rt4_online.astronomy"]
    environment = os.environ.copy()
    if record and "astronomy_env" in record:
        for key in ASTROPY_ENV:
            environment.pop(key, None)
            if key in record["astronomy_env"]:
                environment[key] = record["astronomy_env"][key]
    try:
        with ExitStack() as stack:
            if repair_root is not None:
                # The controller owns the scratch space even if the downloader exits abruptly.
                environment["TMPDIR"] = stack.enter_context(TemporaryDirectory(dir=state))
                mode = "--update-leaps" if update_leaps else "--update" if update_tables else "--repair"
                command.extend([mode, str(repair_root)])
                if result is None or update_leaps or verbose:
                    command.extend(["--log", str(state / "refresh.log")])
            else:
                command.append("--reader")
            if result is not None:
                command.extend(["--result", str(result)])
                if not update_leaps and not verbose:
                    return subprocess.run(command, env=environment, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL).returncode == 0
            if subprocess.run(command, env=environment).returncode == 0:
                return True
    except OSError as exc:
        print(f"[ERROR] Cannot run astronomy check ({exc.strerror}).", flush=True)
    if update_tables or update_leaps:
        resource = "Leap-second" if update_leaps else "IERS"
        print(f"[ERROR] {resource} update failed. Run ./start_archive.sh check-astronomy.", flush=True)
        return False
    print("[WARN] SSDDR scientific operations unavailable. Check the Python environment and run "
          "./start_archive.sh setup-astronomy.", flush=True)
    return False


def update_leap_seconds(record, root, state):
    from .maintenance_config import record_leaps

    with TemporaryDirectory(dir=state) as scratch:
        result = Path(scratch) / "leaps.json"
        if not astronomy(record, repair_root=root, state=state, update_leaps=True, result=result):
            sys.exit(1)
        info = json.loads(result.read_bytes())
    if record and info["changed"]:
        print("[WARN] RELOAD_REQUIRED. Save active sessions, wait for reductions, "
              "then run ./start_archive.sh restart.", flush=True)
    else:
        print("[OK] No worker reload required by this update.", flush=True)
    try:
        record_leaps(state, root, record, info)
    except (OSError, ValueError) as exc:
        raise ValueError("Leap seconds verified, but could not save maintenance diagnostics. "
                         "Check state permissions and space, then repeat update-leap-seconds.") from exc


def start(values, root, state, *, previous=None):
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        raise ValueError("This launcher requires Linux process file descriptors (pidfd).")
    os.close(os.pidfd_open(os.getpid()))
    interval = int(values["RT4_ARCHIVE_REFRESH_INTERVAL"])
    listener = listener_for(values)
    probe = listener.probe_address()
    # Catch a bad edit before stopping a healthy process or preparing astronomy data.
    registry = load_registry()
    print(f"Transition registry: {registry_path()} (SHA-256 {registry.digest})", flush=True)
    if previous:
        if previous["root"] != str(root):
            raise ValueError("The running pilot uses another FITS root. Use a separate state directory per archive.")
        check_port(listener, previous)
        stop(state, previous)
    check_port(listener)
    args = [sys.executable, "-I", "-u", str(Path(sys.prefix) / "bin/rt4fv"), "--integrated", "--no-browser",
            "--host", listener.host, "--port", str(listener.port), "--archive-root", str(root),
            "--archive-index", str(state / "index.zip"), "--archive-enable-all"]
    if values["RT4_ARCHIVE_ALLOW_NETWORK"] == "1":
        print("Trusted network mode. No authentication or TLS. Wildcard binds all interfaces.")
        args.append("--allow-network")
    if values["RT4_ARCHIVE_ALLOW_UPLOADS"] == "1":
        args.extend(["--allow-uploads", "--archive-max-upload-files", values["RT4_ARCHIVE_MAX_UPLOAD_FILES"]])
    if values["RT4_ARCHIVE_ALLOW_REPLACEMENTS"] == "1":
        args.append("--allow-replacements")
    if values["RT4_ARCHIVE_ALLOW_FLAG_WRITES"] == "1":
        args.append("--allow-flag-writes")
        if values["RT4_ARCHIVE_FLAG_WRITE_CIDRS"] is not None:
            args.extend(["--flag-write-cidrs", values["RT4_ARCHIVE_FLAG_WRITE_CIDRS"]])
    if listener.networks:
        args.extend(["--allowed-cidrs", ",".join(map(str, listener.networks))])
    if listener.allowed_hosts:
        args.extend(["--allowed-hosts", ",".join(listener.allowed_hosts)])

    with lock(state / "server.lock") as lease:
        print(f"[OK] Python {sys.version.split()[0]} and archive root", flush=True)
        scientific = astronomy(repair_root=root, state=state)
        update(root, state, "startup")
        environment = dict(os.environ, RT4_PILOT_LOG=str(state / "rt4fv.log"), RT4_PILOT_REVISION=revision(),
                           RT4_PILOT_INTERVAL=str(interval), XDG_STATE_HOME=str(state))
        child = subprocess.Popen(args, start_new_session=True, pass_fds=(lease.fileno(),), env=environment,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        try:
            record = dict(pid=child.pid, interval=interval, birth=psutil.Process(child.pid).create_time(), argv=args,
                          lock_fd=lease.fileno(), probe=probe, host=listener.host, port=listener.port, root=str(root),
                          astronomy_env={key: environment[key] for key in ASTROPY_ENV if key in environment})
            with NamedTemporaryFile(mode="w", dir=state, delete=False) as pending:
                json.dump(record, pending)
            os.replace(pending.name, state / "rt4fv.pid")
            end = monotonic() + READY_TIMEOUT
            while child.poll() is None and monotonic() < end:
                if ready(record) and running(state) == record:
                    status = pilot_refresh.read_status(state)
                    status.update(pid=child.pid, anchor=monotonic())
                    pilot_refresh.write_status(state, status)
                    report(record, state)
                    if not scientific:
                        print("[WARN] HTTP ready for Archive and RT4SV++ Online. SSDDR astronomy unavailable.")
                    return
                sleep(0.25)
            raise ValueError(f"Integrated server exited or failed readiness. See {state / 'rt4fv.log'}")
        except BaseException:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
            (state / "rt4fv.pid").unlink(missing_ok=True)
            raise


def run(action, options=None):
    os.umask(0o077)
    if sys.version_info[:2] != (3, 13) or not callable(getattr(tarfile.TarInfo, "replace", None)):
        raise ValueError("The pilot requires Python 3.13 with TarInfo.replace. Run uv sync --locked --python 3.13.")
    # Keep worker imports isolated when invoked without start_archive.sh.
    os.environ.pop("PYTHONHOME", None)
    os.environ.pop("PYTHONPATH", None)
    os.environ["PYTHONSAFEPATH"] = "1"
    if action in ("start", "restart"):
        from .maintenance_config import startup_hint
        startup_hint()
    values = configuration(quiet=action in ("history", "index"))
    root = Path(values["RT4_ARCHIVE_ROOT"]).expanduser() if values["RT4_ARCHIVE_ROOT"] else None
    state_path = Path(values["RT4_ARCHIVE_STATE"]).expanduser()
    if action == "index":
        from .archive_db import operate
        if options.command == "refresh":
            from .archive_shadow import refresh
            return refresh(state_path, root, options.history_origin)
        if options.command == "compare-reads":
            from .shadow_reads import compare
            return compare(state_path, root, options.history_origin, options.enable)
        if options.command in ("build", "compare"):
            from .archive_shadow import build
            from .shadow_compare import compare
            command = build if options.command == "build" else compare
            return command(state_path, root, options.history_origin)
        return operate(options.command, state_path, root)
    if action == "history":
        from .history_cli import run as history
        require_root(root)
        if os.path.lexists(state_path):
            state_directory(state_path, root, create=False)
        return history(root, state_path, options, values)
    if action == "check-astronomy":
        record = running(state_directory(state_path, root, create=False)) if state_path.exists() else None
        if not astronomy(record):
            sys.exit(1)
        return
    if action in ("start", "restart", "refresh", "molecule-report", "normalize-molecule"):
        require_root(root)
    if (action == "normalize-molecule" and options.apply and options.restore and not options.manifest
            and not (sys.stdin.isatty() and sys.stdout.isatty())):
        raise ValueError("Interactive --apply needs a TTY. For scripts review and specify --manifest.")
    state = state_directory(state_path, root, create=action not in ("stop", "status", "logs"))
    if action == "logs":
        os.execlp("tail", "tail", "-n", "25", "-F", str(state / "rt4fv.log"), str(state / "refresh.log"))
    if action == "status":
        record = running(state)
        if not record:
            raise ValueError("No managed pilot running (missing or stale PID).")
        if not ready(record):
            raise ValueError(f"PID {record['pid']} is running but Archive is not ready.")
        report(record, state)
        pilot_refresh.report(state, record)
        astronomy(record)
        return
    if action == "normalize-molecule":
        from .molecule_write import normalize
        try:
            return normalize(root, state, options, values)
        except BlockingIOError:
            raise ValueError("Archive refresh already running. Check status before retrying.") from None
    if action == "update-astronomy":
        from .maintenance import manual_update
        return manual_update(root, state)
    with lock(state / "operation.lock"):
        record = running(state)
        if action in ("setup-astronomy", "update-leap-seconds"):
            repair_root = Path(record["root"]) if record else root
            require_root(repair_root, for_repair=True)
            if action == "update-leap-seconds":
                return update_leap_seconds(record, repair_root, state)
            if not astronomy(record, repair_root=repair_root, state=state):
                sys.exit(1)
        elif action == "stop":
            stop(state, record)
        elif action in ("refresh", "molecule-report"):
            if record and record["root"] != str(root):
                raise ValueError("The running pilot uses another FITS root.")
            try:
                update(root, state, force_report=action == "molecule-report")
            except BlockingIOError:
                raise ValueError("Archive refresh already running. Check status before retrying.") from None
        else:
            if record and action == "start":
                raise ValueError(f"Pilot already running (PID {record['pid']}).")
            start(values, root, state, previous=record)


def main(*, prog=None):
    if sys.argv[1:2] == ["index"]:
        from .archive_db import DatabaseError, runtime
        parser = argparse.ArgumentParser(prog=f"{prog or 'rt4-online'} index", allow_abbrev=False,
                                         description="Manage the inactive archive database. ZIP remains active. "
                                                     "Use recover to authorize rollback journal recovery.")
        historical = ("build", "refresh", "compare", "compare-reads")
        parser.add_argument("command", choices=["init", "status", "verify", "backup-test", "recover", *historical])
        parser.add_argument("--enable", action="append", help="Limit compare-reads to this live dataset ID (repeatable)")
        parser.add_argument("--history-origin", type=Path, help="Original absolute root in relocated history receipts")

        options = parser.parse_args(sys.argv[2:])
        if options.enable and options.command != "compare-reads":
            parser.error("--enable requires compare-reads")
        if options.history_origin and (options.command not in historical or not options.history_origin.is_absolute()):
            parser.error("--history-origin requires build, refresh, compare or compare-reads and an absolute original root")
        try:
            result = run("index", options)
        except (ValueError, OSError, RuntimeError) as exc:
            code = str(exc) if isinstance(exc, DatabaseError) else "DB_CONFIGURATION"
            result = dict(status="error", error=code)
            if code == "DB_RECOVERY_REQUIRED":
                result["hint"] = "Stop database writers, verify the state directory and run rt4-online index recover."
            if hasattr(exc, "schema_version"):
                result["schema_version"] = exc.schema_version
            if code != "DB_RUNTIME":
                result.update(runtime())
        print(json.dumps(result, sort_keys=True))
        if (result["status"] in ("error", "mismatch", "incomparable")
                or (result["status"] == "missing" and options.command != "status")):
            sys.exit(1)
        return
    if sys.argv[1:2] == ["history"]:
        from .history_cli import main as history
        return history(prog, run)
    parser = argparse.ArgumentParser(prog=prog, allow_abbrev=False, description="Manage the integrated RT4 Online pilot on Linux. See index --help for SQLite diagnostics.")
    parser.add_argument("action", nargs="?", default="start",
                        choices=["start", "stop", "restart", "refresh", "status", "logs", "molecule-report", "normalize-molecule", "history",
                                 "setup-astronomy", "check-astronomy", "update-astronomy", "update-leap-seconds"],
                        help="history lists and previews versioned FITS transactions (history --help). "
                             "molecule-report refreshes without HTTP or FITS writes, normalize-molecule previews changes. "
                             "check-astronomy verifies offline, setup-astronomy repairs missing or invalid "
                             "resources, update-astronomy downloads only IERS A and B, "
                             "update-leap-seconds refreshes only the leap-second table on demand")
    group = parser.add_argument_group("normalize-molecule (dry-run unless --apply)")
    group.add_argument("--manifest", type=Path, help="Pin the current private manifest.json for scripted use (no prompt or automatic refresh)")
    group.add_argument("--apply", action="store_true", help="Without --manifest, find or refresh the report and confirm the plan in a TTY (default no)")
    group.add_argument("--restore", help="Restore selected originals from a committed normalization transaction")
    group.add_argument("--acknowledge-conflict", action="store_true", help="Confirm other-line labels by explicit observation ID or --status OTHER_TRANSITION")
    for field in ("source", "band", "transition", "status", "observation"):
        group.add_argument("--" + field, action="append", help="Repeatable exact filter (observation uses report ID)")
    options = parser.parse_args()
    if options.action == "history":
        parser.error("Use history as the first argument. See history --help.")
    if options.action != "normalize-molecule" and any(v for k, v in vars(options).items() if k != "action"):
        parser.error("Normalization options require normalize-molecule")
    try:
        run(options.action, options)
    except (ValueError, OSError, subprocess.SubprocessError, psutil.Error) as exc:
        sys.exit(f"Pilot error: {exc}")


if __name__ == "__main__":
    main(prog="./start_archive.sh")
