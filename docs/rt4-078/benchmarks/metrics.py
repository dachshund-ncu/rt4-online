"""Process-local probes for the ZIP implementation. All durations in seconds."""

from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import resource
from time import perf_counter
from unittest.mock import patch
from zipfile import ZipFile

from rt4_online import archive_live as live, archive_pilot as reader, archive_staging, molecule


def writes():
    return {k: int(v) for line in Path("/proc/self/io").read_text().splitlines()
            for k, v in [line.split(":")] if k in ("wchar", "write_bytes")}


class Metrics(ExitStack):
    def __init__(self, index):
        super().__init__()
        self.index = index
        self.times = Counter()
        self.stats = []

    def probe(self, module, name, key):
        original = getattr(module, name)

        def measured(*args, **kwargs):
            start = perf_counter()
            result = original(*args, **kwargs)
            self.times[key] += perf_counter() - start
            return result

        self.enter_context(patch.object(module, name, measured))

    def monitor(self):
        # Only the outer generator is wrapped. Charge time spent advancing it,
        # excluding work the caller performs between yields.
        walk = live.walk

        def traverse(*args, **kwargs):
            it = walk(*args, **kwargs)
            while True:
                start = perf_counter()
                row = next(it, None)
                self.times["walk"] += perf_counter() - start
                if row is None:
                    return
                yield row

        self.enter_context(patch.object(live, "walk", traverse))
        read = ZipFile.read
        cache_id = None
        loads = json.loads

        def parse(data, *args, **kwargs):
            nonlocal cache_id
            start = perf_counter()
            result = loads(data, *args, **kwargs)
            if id(data) == cache_id:
                self.times["cache_json"] += perf_counter() - start
                cache_id = None
            return result

        self.enter_context(patch.object(json, "loads", parse))

        def inflate(zipped, name, *args, **kwargs):
            nonlocal cache_id
            start = perf_counter()
            raw = read(zipped, name, *args, **kwargs)
            if name == "cache.json":
                cache_id = id(raw)
                self.times["cache_inflate"] += perf_counter() - start
            return raw

        self.enter_context(patch.object(ZipFile, "read", inflate))
        publish = live.publish

        def stage(*args, **kwargs):
            start = perf_counter()
            publish(*args, **kwargs)
            self.times["stage_zip"] += perf_counter() - start
            self.times["zip_bytes"] += args[0].stat().st_size

        self.enter_context(patch.object(live, "publish", stage))
        # Measure just the final rename and directory sync, also for nested
        # refreshes from the import and replacement protocols.
        replace, fsync = os.replace, os.fsync
        pending = False

        def rename(src, dst, *args, **kwargs):
            nonlocal pending
            start = perf_counter()
            result = replace(src, dst, *args, **kwargs)
            if dst == self.index:
                pending = True
                self.times["commit_zip"] += perf_counter() - start
            return result

        def sync(fd):
            nonlocal pending
            start = perf_counter()
            fsync(fd)
            if pending:
                pending = False
                self.times["commit_zip"] += perf_counter() - start

        self.enter_context(patch.object(os, "replace", rename))
        self.enter_context(patch.object(os, "fsync", sync))
        scan = live.scan

        def inventory(*args, **kwargs):
            start = perf_counter()
            data = scan(*args, **kwargs)
            self.times["scan"] += perf_counter() - start
            self.stats.append(data[3])
            return data

        self.enter_context(patch.object(live, "scan", inventory))
        for module, name, key in (
            (reader, "read_cards", "header_cards"),
            (archive_staging, "read_observation", "decode_upload"),
            (live, "read_observation", "decode_live"),
            (live, "group_observations", "classify_group"),
            (live, "live_flags", "flags"),
            (live, "verify_inputs", "verify"),
            (molecule, "publish_report", "molecule"),
            (live.LiveArchive, "_read_generation", "catalogue"),
        ):
            self.probe(module, name, key)

    def start(self):
        self.monitor()
        self.before = writes()
        self.started = perf_counter()

    def finish(self, case):
        elapsed = perf_counter() - self.started
        io = {k: v - self.before[k] for k, v in writes().items()}
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        fields = ("fits_files", "datasets", "review_files", "candidate_files", "reused",
                  "scanned", "published", "molecule", "modified", "added", "flag_changes")
        return dict(case=case, wall=round(elapsed, 6), peak_kib=rss, **io,
                    index_bytes=self.index.stat().st_size,
                    probes={k: round(v, 6) for k, v in sorted(self.times.items())},
                    scans=[{k: row[k] for k in fields if k in row} for row in self.stats])
