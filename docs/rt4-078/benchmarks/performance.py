"""Linux-only B5.5 comparisons on newly created B4 fixtures. Never point at a live state."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import ctypes
from itertools import chain
import json
import os
from pathlib import Path
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
from time import monotonic, process_time
from unittest.mock import patch

from delta_bench import KEY, mutations
from read_fixture import fixtures
from rt4_online import archive_db as store, archive_live as live, archive_shadow as shadow
from rt4_online import archive_sqlite as sql, molecule, shadow_compare
from rt4_online.archive_delta import Delta

SCRIPT = Path(__file__).resolve()
ORIGINAL = Path(os.environ["B5_REFERENCE"]).resolve()


def instrument(stack, counters):
    def counted(fn, key):
        def run(*a, **kw):
            counters[key] += 1
            return fn(*a, **kw)
        return run

    directory_open = os.open in os.supports_dir_fd
    for obj, names in [(os, ("stat", "lstat", "fstat", "open", "listdir")), (json, ("loads",)),
                       (live, ("read_observation",)), (molecule, ("diagnose",))]:
        for name in names:
            stack.enter_context(patch.object(obj, name, counted(getattr(obj, name), name)))

    if directory_open:
        stack.enter_context(patch.object(os, "supports_dir_fd", os.supports_dir_fd | {os.open}))

    class Count(sqlite3.Connection):
        def execute(self, query, *args):
            counters["execute"] += 1
            cur = super().execute(query, *args)
            match = re.search(r"FROM\s+(?:json_each\(\?\) s CROSS JOIN )?(\w+)", query, re.I)
            if match:
                name = "rows_" + match[1]
                def row(cursor, values):
                    counters[name] += 1
                    return values
                cur.row_factory = row
            return cur

        def executemany(self, *args):
            counters["executemany"] += 1
            return super().executemany(*args)

    connect = sqlite3.connect
    stack.enter_context(patch.object(sqlite3, "connect",
                                     lambda *a, **kw: connect(*a, **kw, factory=Count)))


def measure(work, state, engine, case, detailed):
    root, index = work / "fits", state / "index.zip"
    counts = ctypes.CDLL(None).written_bytes
    counts.restype = ctypes.c_uint64
    calls, locks, probes, times = Counter(), [], [], {}

    def new_reader():
        return live.LiveArchive(root, index, KEY) if engine == "zip" else sql.SQLiteIndex(state, root, KEY)

    try:
        reader = new_reader()
        reader.read()
    except (store.DatabaseError, live.ArchiveConfigError):
        reader = None

    def latency():
        start = monotonic()
        try:
            assert (reader or new_reader()).read().select(KEY)
            status = "ok"
        except (store.DatabaseError, live.ArchiveConfigError) as exc:
            status = str(exc) if isinstance(exc, store.DatabaseError) else "ArchiveConfigError"
        return dict(status=status, ms=round((monotonic() - start) * 1000, 4))

    with ThreadPoolExecutor(1) as pool, ExitStack() as stack:
        lock, scan = live.publication_lock, live.scan

        @contextmanager
        def timed_lock(*args, **kwargs):
            with lock(*args, **kwargs) as parent:
                start = monotonic()
                if locks and engine == "zip":
                    probes.append(pool.submit(latency))
                yield parent
                locks.append(round(monotonic() - start, 6))

        def timed_scan(*args, **kwargs):
            before = monotonic()
            result = scan(*args, timings=times, **kwargs)
            times["scan"] = monotonic() - before
            times["discovery"] = times["scan"] - times["classification"] - times["decode"]
            return result

        obj, method = (Delta, "verify") if engine == "fast" else (shadow, "verify_rows")
        check = getattr(obj, method)

        def staged(*args):
            probes.append(pool.submit(latency))
            return check(*args)

        stack.enter_context(patch.object(live, "publication_lock", timed_lock))
        stack.enter_context(patch.object(obj, method, staged))
        if detailed:
            instrument(stack, calls)

        previous = [counts(i) for i in range(3)]
        start, cpu = monotonic(), process_time()
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        if case == "verify":
            result = store.operate("verify", state, root)
            assert result["integrity"] == "ok"
            report = dict(verified=True)
        elif engine == "zip":
            audit = {}
            with live.refresh_lock(index), patch.object(live, "scan", timed_scan):
                stats = live.refresh_locked(root, index, audit=audit)
            before = monotonic()
            for _ in molecule.rows(**audit):
                pass
            times["molecule"] = monotonic() - before
            report = dict(published=stats["published"], scan=stats, reclassified=stats["fits_files"],
                          audited=stats["fits_files"], zip_bytes=index.stat().st_size if stats["published"] else 0)
        else:
            result = shadow.refresh(state, root)
            times = result["seconds"]
            report = {k: result[k] for k in ("published", "scan", "changes", "summaries", "affected",
                                            "reclassified", "files", "digest", "rows")}
            report.update(audited=result.get("audited", result["reclassified"]),
                          loaded=result.get("loaded", result["scan"]["fits_files"] - result["scan"]["added"]
                                            + result["scan"]["removed"]),
                          validation=result.get("validation", "full"), scope=result.get("scope", "archive"))
        times["wall"] = monotonic() - start
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        times["cpu"] = (process_time() - cpu + after.ru_utime + after.ru_stime -
                        children.ru_utime - children.ru_stime)
        report.update(seconds={k: round(v, 6) for k, v in times.items()}, locks=locks,
                      peak_kib=int(Path("/proc/self/status").read_text().split("VmHWM:")[1].split()[0]),
                      writes=dict(zip(("database", "journal", "wal"), (counts(i) - previous[i] for i in range(3)))))
        if probes:
            report["reader"] = probes[0].result()
        if detailed:
            report["calls"] = dict(calls)
    report["after"] = latency()
    assert report["after"]["status"] == "ok"
    return report


def child(work, state, engine, case, trial):
    if engine in ("b5", "zip"):
        assert Path(shadow.__file__).is_relative_to(ORIGINAL)
    if case == "interrupt":
        apply = Delta.apply
        def stop(self, db):
            db.execute("PRAGMA cache_size=8")
            apply(self, db)
            os._exit(73)
        with patch.object(Delta, "apply", stop):
            shadow.refresh(state, work / "fits")
        raise AssertionError("No publication")
    recovery = {}
    if case == "retry" and engine != "zip":
        command = [sys.executable, SCRIPT, work, "child", state, engine, "interrupt", trial]
        assert subprocess.run(command).returncode == 73
        start = monotonic()
        recovery["recovered"] = store.recover(state, work / "fits")["recovered"]
        recovery["recovery_seconds"] = round(monotonic() - start, 6)
    result = measure(work, state, engine, case, trial == "detail")
    if case == "noop" and trial != "detail":
        result["warm"] = measure(work, state, engine, case, False)
    print(json.dumps(dict(engine=engine, case=case, trial=trial, **result, **recovery)))


def prepare(work, large):
    root, state = fixtures(work, large)
    if not large:
        from test_archive_collections import variant
        variant(root / "109.871+2.114/m_band/alias.fits", "alias")
    store.initialize(state, root)
    live.refresh(root, state / "index.zip")
    shadow.build(state, root)


def check_tables(left, right):
    """Compare every column except generation bookkeeping, outside all timers."""
    from rt4_online.shadow_rows import TABLES, row_hash, table_hash
    def digest(state):
        with store.connection(state / "db/archive.db") as db:
            return {t: table_hash(row_hash(row) for row in db.execute(f"SELECT * FROM {t}")) for t in TABLES}
    assert digest(left) == digest(right)


def profile(work):
    import cProfile
    assert Path(shadow.__file__).is_relative_to(ORIGINAL)
    folder = work / "fits/107.29+5.64/m_band"
    for scenario in ("noop", "add"):
        if scenario == "add":
            shutil.copyfile(folder / "0.fits", folder / "added.fits")
        with cProfile.Profile() as profiler:
            print(shadow.refresh(work / "state", work / "fits"))
        profiler.dump_stats(str(work / (scenario + ".prof")))


def large_cases(work):
    folder = work / "fits/107.29+5.64/m_band"
    yield "noop"
    shutil.copyfile(folder / "0.fits", folder / "added.fits")
    yield "g107"
    (folder / "flagged_obs.dat").write_text("0.fits\n0.fits\nadded.fits\n")
    yield "flag"
    for i in range(100):
        shutil.copyfile(folder / "0.fits", folder / f"batch{i}.fits")
    yield "batch"


def suite(work, large):
    sys.path.insert(0, str(Path("tests").resolve()))
    assert subprocess.check_output(["git", "-C", ORIGINAL, "rev-parse", "HEAD"], text=True).strip().startswith("68ed4dd")
    counter = Path(os.environ["COUNTER"]).resolve(strict=True)
    trials = ("1", "2", "3", "detail")
    root = work / "fits"
    # Start all repetitions from independently verified copies. Keep a single
    # filesystem and apply each mutation exactly once for all participants.
    def setup(trial):
        for engine, source in [("zip", "state"), ("b5", "state"), ("fast", "fast")]:
            state = work / (engine + trial)
            state.mkdir(mode=0o700)
            if engine == "zip":
                shutil.copyfile(work / source / "index.zip", state / "index.zip")
            else:
                store.backup(work / source / "db/archive.db", state / "db")
                if engine == "fast":
                    assert not shadow.refresh(state, root)["published"]

    def run(job):
        engine, trial, case = job
        source = SCRIPT.parents[3] if engine == "fast" else ORIGINAL
        state = work / (engine + trial)
        command = [sys.executable, SCRIPT, work, "child", state, engine, case, trial]
        env = dict(os.environ, LD_PRELOAD=str(counter), PYTHONPATH=str(source / "src"))
        return json.loads(subprocess.check_output(command, env=env))

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(setup, trials))
        cases = large_cases(work) if large else mutations(work)
        for case in chain(cases, ("verify",)):
            if case.startswith("noop") and case != "noop":
                continue
            print(case, file=sys.stderr, flush=True)
            runs = {}
            for engine in ("zip", "b5", "fast"):
                if case == "verify" and engine == "zip":
                    continue
                jobs = [(engine, t, case) for t in trials]
                runs[engine] = list(pool.map(run, jobs))
                print(json.dumps(runs[engine]), flush=True)
            if case != "verify":
                for old, new in zip(runs["b5"], runs["fast"], strict=True):
                    assert old["files"] == new["files"] and old["changes"] == new["changes"]
                assert len({r["digest"] for r in runs["fast"]}) == 1
                assert len({r["digest"] for r in runs["b5"]}) == 1
                if not large:
                    check_tables(work / "b51", work / "fast1")
                    for name in ("b5", "fast"):
                        shutil.copyfile(work / "zip1/index.zip", work / (name+"1") / "index.zip")
                    assert shadow_compare.compare(work / "fast1", root)["status"] == "equivalent"


if __name__ == "__main__":
    os.umask(0o077)
    work, action = Path(sys.argv[1]).absolute(), sys.argv[2]
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    if action == "child":
        child(work, Path(sys.argv[3]), *sys.argv[4:])
    elif action == "prepare":
        prepare(work, sys.argv[3] == "large")
    elif action == "prepare-fast":
        args = work / "fast", work / "fits"
        store.initialize(*args)
        shadow.build(*args)
    elif action == "profile":
        profile(work)
    elif action == "check":
        check_tables(work / "b51", work / "fast1")
    elif action == "suite":
        suite(work, sys.argv[3] == "large")
    else:
        raise SystemExit("Unknown action")
