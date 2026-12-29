"""Monotonic scheduling and status for the Linux managed pilot."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Event, Thread
from time import monotonic

from .archive_live import refresh_lock
from .operations import events, log_handler


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_status(state):
    try:
        return json.loads((state / "refresh.json").read_text())
    except FileNotFoundError:
        return {}


def write_status(state, data):
    with NamedTemporaryFile(mode="w", dir=state, delete=False) as pending:
        try:
            json.dump(data, pending)
            pending.close()
            os.replace(pending.name, state / "refresh.json")
        finally:
            Path(pending.name).unlink(missing_ok=True)


def remaining(status, interval, now):
    return interval - (now - status["anchor"])


def refreshing(state):
    try:
        with refresh_lock(state / "index.zip"):
            return False
    except BlockingIOError:
        return True


def report(state, record):
    interval = record.get("interval", 0)
    status = read_status(state)
    busy = refreshing(state)
    mode = "enabled" if interval else "disabled"
    next_run = "none"
    if interval and status.get("pid") == record["pid"]:
        delay = remaining(status, interval, monotonic())
        try:
            next_run = (datetime.now(timezone.utc) + timedelta(seconds=max(0, delay))).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OverflowError:
            next_run = "beyond calendar range"
        if busy:
            next_run = "after completion"
    print(f"Automatic refresh {mode} ({interval}s). Next: {next_run}. Refresh running: {'yes' if busy else 'no'}.")
    print(f"Last successful refresh: {status.get('success', 'none')}. Last duration: {status.get('duration', '-')}s.")
    if "index" in status:
        print(f"Last attempt: index {status['index']}, MOLECULE {status['molecule']}. "
              f"Created: {status.get('created') or '-'}. Verified: {status.get('verified') or '-'}.")
    if status.get("failure"):
        print(f"Last refresh failure: {status['failure']}")


def run_worker(stop, root, state, interval):
    command = [sys.executable, "-I", "-B", "-m", "rt4_online.pilot_refresh",
               str(os.getpid()), str(root), str(state), str(interval)]
    with subprocess.Popen(command, close_fds=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as worker:
        while worker.poll() is None:
            if stop.wait(0.2):
                worker.terminate()
                try:
                    worker.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    worker.kill()
                return
        if worker.returncode:
            raise RuntimeError(f"Refresh worker exited with code {worker.returncode}")


def worker_failure(state, anchor, duration):
    """Cover spawn failures and abnormal exits without redirecting the server's logger."""
    with refresh_lock(state / "index.zip"):
        status = read_status(state)
        if status["anchor"] != anchor:
            return
        reason = "Refresh worker failed. Check rt4fv.log, worker memory and the installed environment."
        status.update(failure=f"{utc()} automatic {reason}", anchor=monotonic(),
                      duration=round(duration, 3), trigger="automatic")
        write_status(state, status)
        handler = log_handler(state / "refresh.log")
        try:
            handler.handle(logging.LogRecord(events.name, logging.ERROR, __file__, 0,
                           "Refresh failed trigger=automatic elapsed=%.3fs reason=%s", (duration, reason), None))
        finally:
            handler.close()


def schedule(stop, root, state, interval):
    while not stop.is_set():
        try:
            status = read_status(state)
            # The launcher arms the timer only after its successful HTTP probe.
            if status.get("pid") != os.getpid():
                stop.wait(0.25)
                continue
            delay = remaining(status, interval, monotonic())
            if delay > 0:
                stop.wait(min(delay, 86400))
                continue
            if refreshing(state):
                stop.wait(min(interval, 5))
                continue
            start = monotonic()
            try:
                run_worker(stop, root, state, interval)
            except (OSError, RuntimeError):
                events.exception("Automatic refresh worker could not start or exited abnormally")
                worker_failure(state, status["anchor"], monotonic() - start)
            # Busy manual scan or an interrupted child. Never spin on an expired timer.
            if not stop.is_set() and read_status(state)["anchor"] == status["anchor"]:
                stop.wait(min(interval, 5))
        except Exception:
            events.exception("Automatic refresh worker failed. Check refresh.log and state directory permissions.")
            stop.wait(min(interval, 86400))


@contextmanager
def scheduler(root, state, interval):
    if not interval:
        yield
        return
    stop = Event()
    thread = Thread(target=schedule, args=(stop, root, state, interval), name="archive-refresh")
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


if __name__ == "__main__":
    # Linux managed launches only. Also stop if the serving process dies abruptly.
    import ctypes
    from .pilot import RefreshError, update

    parent, root, state, interval = sys.argv[1:]
    PR_SET_PDEATHSIG = 1
    if ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0) or os.getppid() != int(parent):
        sys.exit(1)

    def shutdown(_sig, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    os.nice(5)
    try:
        update(Path(root), Path(state), "automatic", interval=int(interval))
    except BlockingIOError:
        pass  # A manual scan owns the lease.
    except RefreshError:
        pass
