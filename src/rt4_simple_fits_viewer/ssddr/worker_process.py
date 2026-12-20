"""Keep imports warm for serialized jobs on private prepared snapshots."""

import json
from os import link
from shutil import copyfile
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
from weakref import finalize

BASELINE_REJECTED = 4


def worker_failure(directory, status, message):
    if status in (2, 3, BASELINE_REJECTED):
        return (directory / "error.txt").read_text(encoding="utf-8"), 503 if status == 3 else 422
    return message, 500


def clone_snapshot(source, destination, names=("prepared.pickle", "native.npy", "cache.pickle")):
    for name in names:
        path = source / name
        if path.exists():
            try:
                link(path, destination / name)
            except OSError:
                copyfile(path, destination / name)


def read_replies(stream, replies):
    try:
        with stream:
            for line in stream:
                replies.put(line)
    finally:
        replies.put(None)


def stop(process):
    process.kill()
    process.wait()
    process.stdin.close()


class ViewWorker:
    """Run one job at a time under the caller's existing scientific slot."""

    def __init__(self, timeout):
        self.timeout = timeout
        self.process = None

    def run(self, directory):
        if self.process is None or self.process.poll() is not None:
            self.close()
            self.process = subprocess.Popen(
                [sys.executable, "-m", "rt4_simple_fits_viewer.ssddr.worker", "serve"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
            )
            self.cleanup = finalize(self, stop, self.process)
            self.replies = Queue()
            Thread(target=read_replies, args=(self.process.stdout, self.replies), daemon=True).start()
        try:
            self.process.stdin.write(json.dumps(str(directory)) + "\n")
            self.process.stdin.flush()
            reply = self.replies.get(timeout=self.timeout)
            if reply is not None:
                return int(reply)
        except Empty:
            self.close()
            raise subprocess.TimeoutExpired("SSDDR view", self.timeout) from None
        except (BrokenPipeError, ValueError):
            pass
        self.close()
        return 1

    def close(self):
        if self.process is not None:
            self.cleanup()
            self.process = None
