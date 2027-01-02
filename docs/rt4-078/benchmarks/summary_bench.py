"""One isolated process per stage. Use only on new read_fixture trees."""

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import sqlite3
from statistics import median
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

import read_bench
from read_fixture import fixtures
from rt4_online import archive_db, archive_schema, archive_shadow, archive_sqlite as sql


def build(work, state):
    root = work / "fits"
    if state.exists():
        raise FileExistsError(state)
    init = archive_db.initialize(state, root)
    report = archive_shadow.build(state, root)
    path = archive_db.location(state, root)
    with archive_db.connection(path) as db:
        pages = dict(db.execute("""SELECT name, sum(pgsize) FROM dbstat
                                   WHERE name LIKE '%dataset_summary%' GROUP BY name"""))
    return dict(schema=archive_schema.VERSION, sqlite=sqlite3.sqlite_version,
                init_seconds=init["initialization_seconds"], seconds=report["seconds"],
                files=report["files"], rows=report["rows"], database_bytes=path.stat().st_size,
                summary_bytes=pages, peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def read(work, state, case):
    def factory(*args):
        return sql.SQLiteIndex(state, work / "fits", **(
            {"enabled": read_bench.LARGE} if case == "restricted" else {"enable_all": True}))

    if case == "open":
        with patch.object(read_bench, "backend", factory):
            return read_bench.measure(work, "sqlite", "open")
    connect = sqlite3.connect
    selects, results = [], {}

    def traced(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if path != ":memory:":
            db.set_trace_callback(lambda q: selects.append(q) if q.lstrip().startswith("SELECT") else None)
        return db

    def run(name, action, repeat=1):
        times, counts = [], []
        for _ in range(repeat):
            selects.clear()
            start = perf_counter()
            result = action()
            times.append(1000 * (perf_counter() - start))
            counts.append(len(selects))
        results[name] = dict(ms=times, selects=counts)
        return result

    def start():
        index = factory()
        index.read()
        return index

    with patch.object(sqlite3, "connect", traced):
        reader = run("start", start)
        first = run("first_page", lambda: reader.read().catalogue())
        run("page", lambda: reader.read().catalogue(), 5)
        results["peak_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if case == "all":
            run("generation", reader.read, 5)
            assert run("search", lambda: reader.read().search("G107.29"), 5) == tuple(read_bench.LARGE)
            assert run("filter", lambda: reader.read().search(
                directory="107.29+5.64", band="m_band", line="CH3OH 6668"), 5) == tuple(read_bench.LARGE)
            assert run("small", lambda: reader.read().select(read_bench.SMALL), 5).count == 4
            if work.name == "full":
                assert run("g107", lambda: reader.read().select(read_bench.LARGE), 5).count == 3612
    # Compare every B4 field and the ordering outside the timed interval.
    rendered = json.dumps([(k, asdict(v)) for k, v in first.choices.items()], default=str, allow_nan=False)
    results["catalogue_sha256"] = sha256(rendered.encode()).hexdigest()
    results["datasets"] = len(first.choices)
    return results


def plans(work):
    from rt4_online.archive_summaries import CATALOGUE, ORPHAN

    results = {}
    for kind, keys in (("all", None), ("restricted", read_bench.LARGE)):
        reader = sql.SQLiteIndex(work / "b45", work / "fits", keys, enable_all=keys is None)
        snapshot = reader.read()
        clause, args = snapshot._datasets(keys)
        queries = (CATALOGUE + clause, ORPHAN + (" AND s.dataset_id" + sql.IDS if keys else "") + " LIMIT 1")
        with snapshot.connection() as db:
            results[kind] = [[row[3] for row in db.execute("EXPLAIN QUERY PLAN " + q, args)] for q in queries]
    return results


def suite(base):
    report = dict(python=sys.version.split()[0], builds={}, reads={})
    for size in ("small", "wide", "full"):
        for tag in ("b4", "b45"):
            report["builds"][tag + "_" + size] = json.loads((base / f"{tag}-{size}-build.json").read_text())
        for case in (("all", "restricted", "open") if size == "full" else ("all",)):
            runs = {"b4": [], "b45": []}
            for _ in range(3):
                for tag, samples in runs.items():
                    env = dict(os.environ, PYTHONPATH=str(base / "base/src" if tag == "b4" else Path("src").resolve()))
                    samples.append(json.loads(subprocess.check_output(
                        [sys.executable, __file__, str(base / size), "read", tag, case], env=env)))
            if case != "open":
                assert len({r["catalogue_sha256"] for group in runs.values() for r in group}) == 1
            for tag, samples in runs.items():
                summary = {}
                for name, value in samples[0].items():
                    if isinstance(value, dict):
                        times = [ms for r in samples for ms in r[name]["ms"]]
                        counts = sorted({n for r in samples for n in r[name]["selects"]})
                        summary[name] = dict(n=len(times), median_ms=round(median(times), 4), selects=counts)
                    elif isinstance(value, str):
                        summary[name] = value
                    else:
                        summary[name] = round(median(r[name] for r in samples), 4)
                report["reads"][f"{tag}_{size}_{case}"] = summary
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(base / "full/rules.yaml")
    report["plans"] = plans(base / "full")
    return report


if __name__ == "__main__":
    os.umask(0o077)
    work = Path(sys.argv[1]).absolute()
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    action = sys.argv[2]
    if action == "fixtures":
        fixtures(work, work.name == "full", wide=work.name == "wide")
    elif action == "build":
        print(json.dumps(build(work, work / sys.argv[3]), indent=2))
    elif action == "read":
        print(json.dumps(read(work, work / sys.argv[3], sys.argv[4])))
    elif action == "suite":
        print(json.dumps(suite(work), indent=2))
