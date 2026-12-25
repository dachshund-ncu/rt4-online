"""Local read-only RT4-017 benchmark. See docs/rt4-017.md."""
# ruff: noqa: E402 -- capture GIL state before scientific imports.
import argparse
import cProfile
import gc
import json
import os
from collections import Counter
from contextlib import nullcontext
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
import sys
import tempfile
import threading
from time import perf_counter

gil = getattr(sys, "_is_gil_enabled", lambda: True)
startup = gil()

import fitsio
import psutil
import ncu_salsa_rt4 as salsa
import rt4_online
from ncu_salsa_rt4 import FitsIngestionPool, FitsSpectrum, SpectralDataset
from rt4_online.archive import ArchiveMember
from rt4_online.cli import resolve_fits_paths
from rt4_online.datasets import load_dataset, original_properties


class Monitor:
    """Sample process tree totals and private scratch high water marks."""
    def __init__(self, path, pid=None, *, include_spools=False):
        self.include_spools = include_spools
        self.path = path
        self.root = psutil.Process(pid)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.sample)
        self.peak = Counter()

    def snapshot(self):
        totals = Counter()
        for proc in [self.root, *self.root.children(recursive=True)]:
            times = proc.cpu_times()
            totals["cpu"] += times.user + times.system
            info = proc.memory_full_info()
            totals["rss"] += info.rss
            totals["pss"] += getattr(info, "pss", 0)
            totals["writes"] += proc.io_counters().write_chars
        try:
            paths = [f for f in self.path.rglob("*") if f.is_file()]
            if self.include_spools:
                for fd in Path(f"/proc/{self.root.pid}/fd").iterdir():
                    try:
                        if os.readlink(fd).startswith(str(self.path) + "/"):
                            paths.append(fd)
                    except FileNotFoundError:
                        continue
            sizes = {}
            for f in paths:
                try:
                    stat = f.stat()
                    sizes[stat.st_dev, stat.st_ino] = stat.st_size
                except FileNotFoundError:
                    continue
            totals["temp"] = sum(sizes.values())
        except FileNotFoundError:
            pass
        self.peak |= totals

    def sample(self):
        while not self.done.wait(.05):
            try:
                self.snapshot()
            except (psutil.Error, OSError):
                pass

    def __enter__(self):
        self.snapshot()
        self.start = {key: self.peak[key] for key in ("cpu", "writes")}
        self.thread.start()
        self.t = perf_counter()
        return self

    def __exit__(self, *_):
        self.wall = perf_counter() - self.t
        self.done.set()
        self.thread.join()
        self.snapshot()
        self.peak.subtract(self.start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("modes", nargs="+", choices=("native", "online", "archive", "p1", "p2", "p4", "t2", "t4"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--map", action="store_true", help="Time downstream circular map and RT4B packet separately")
    args = parser.parse_args()
    imported = gil()
    start = perf_counter()
    files = [Path(p) for p in resolve_fits_paths([str(args.folder / "*.fits")])][:args.limit]
    discovery = perf_counter() - start
    digest = sha256()
    if not files:
        parser.error("No local FITS files found")
    for path in files:
        digest.update(path.name.encode() + b"\0" + sha256(path.read_bytes()).digest())
    FitsSpectrum(str(files[0]))
    print(json.dumps(dict(gil=[startup, imported, gil()], python=sys.version, salsa=salsa.__file__,
                          online=rt4_online.__file__, discovery=discovery, count=len(files),
                          size=sum(p.stat().st_size for p in files), digest=digest.hexdigest(),
                          cfitsio=fitsio.cfitsio_version(), threads=fitsio.cfitsio_is_reentrant(),
                          packages={n: version(n) for n in ("fitsio", "numpy", "astropy", "pyerfa",
                                                          "pandas", "psutil", "flask", "werkzeug")})), flush=True)
    resources = rt4_online.create_app().extensions["resources"]
    members = None
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        tempfile.tempdir = directory
        for mode in args.modes:
            if mode == "archive" and members is None:
                members = [ArchiveMember(p.parent, Path(p.name), p.stat().st_size,
                                         sha256(p.read_bytes()).hexdigest(), FitsSpectrum(str(p)).mjd)
                           for p in files]
            workers = int(mode[1:]) if mode.startswith(("p", "t")) else 1
            if mode.startswith("t") and not fitsio.cfitsio_is_reentrant():
                continue
            pool = FitsIngestionPool(workers) if mode.startswith("p") else nullcontext()
            start = perf_counter()
            with pool as executor:
                init = perf_counter() - start
                for run in range(args.repeat):
                    gc.collect()
                    profile = cProfile.Profile() if args.profile else nullcontext()
                    bridge = 0.0
                    with Monitor(root) as monitor, profile:
                        if mode in ("online", "archive"):
                            with resources.begin("load") as ticket:
                                data = load_dataset(members if mode == "archive" else files, reservation=ticket)
                            count = data.sample_count
                        else:
                            data = SpectralDataset.from_fits(files, process_pool=executor,
                                                             max_workers=1 if executor else workers)
                            count = sum(r.channel_count for r in data)
                            if executor:
                                # Separate optimistic bridge cost on trusted local fixtures.
                                # No server admission and no copying of numeric payloads.
                                start_bridge = perf_counter()
                                adapters = []
                                for record in data:
                                    path = record.identity.source_path
                                    with fitsio.FITS(path) as hdus:
                                        primary = hdus[0].read_header()
                                    cards = {c.keyword: c.value for c in record.metadata.header_cards}
                                    adapter = record.to_fits_spectrum(writable=False)
                                    adapter.viewer_properties = original_properties(path, (primary, cards))
                                    adapters.append(adapter)
                                bridge = perf_counter() - start_bridge
                    if executor:
                        assert len(adapters) == len(files)
                        del adapters, adapter, record
                    if args.profile:
                        profile.dump_stats(str(args.profile) + "-" + mode)
                    assert not resources.active and not list(root.iterdir())
                    print(json.dumps(dict(mode=mode, run=run, init=init, samples=count, wall=monitor.wall,
                                          bridge=bridge, used=getattr(data, "loading_workers", 1),
                                          files_s=len(files)/monitor.wall, samples_s=count/monitor.wall,
                                          **monitor.peak)), flush=True)
                    if args.map and mode == "online":
                        from rt4_online.api.binary import array_packet
                        from rt4_online.api.services import native_map_data
                        start_map = perf_counter()
                        result = native_map_data(data)
                        ready = perf_counter()
                        packet = array_packet(data.id, 1, "native-map", result)
                        packed = perf_counter()
                        while packet.read(65536):
                            pass
                        print(json.dumps(dict(map_s=ready-start_map, pack_s=packed-ready, bytes=packet.length,
                                              stream_s=perf_counter()-packed)), flush=True)
                        packet.close()
                        del packet, result
                    del data
                start = perf_counter()
            print(json.dumps(dict(closed=mode, shutdown=perf_counter()-start)), flush=True)


if __name__ == "__main__":
    main()
