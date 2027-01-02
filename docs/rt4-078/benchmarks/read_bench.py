"""Isolated B4 measurements. Run only on fresh read_fixture.py trees."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import resource
import sqlite3
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from rt4_online import archive_live as live, archive_shadow as shadow, archive_sqlite as sql
from rt4_online import archive_download, create_app
from rt4_online.main import routes
from read_fixture import prepare

SMALL = [live.dataset_id("sample000", "CH3OH 6668")]
LARGE = [live.dataset_id("sample001", "CH3OH 6668")]


def backend(work, engine):
    state, root = work / "state", work / "fits"
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    if engine == "zip":
        return live.LiveArchive(root, state / "index.zip", None, enable_all=True)
    return sql.SQLiteIndex(state, root, enable_all=True)


def plans(snapshot):
    with snapshot.connection() as db:
        db.create_function("rt4_matches", 4, sql.search_term, deterministic=True)
        clause, args = snapshot._datasets(None, "107.29+5.64", "m_band", "CH3OH 6668", "G107")
        queries = {
            "headers": (sql.HEADERS + sql.ORDER, ()),
            "source": (sql.SEARCH + clause, args),
            "selected": (sql.HEADERS + " WHERE d.dataset_id" + sql.IDS + sql.ORDER, (json.dumps(LARGE),)),
            "members": (sql.MEMBERS, (json.dumps(LARGE),)),
            "history": (sql.HISTORY, (json.dumps(LARGE),)),
            "digest": (sql.PHYSICAL + " WHERE sha256=? ORDER BY rowid", ("",)),
            "spectrum": (sql.PHYSICAL + " WHERE spectral_sha256=? ORDER BY rowid", ("",)),
            "replacement": (sql.PHYSICAL + " WHERE fits_object=? AND line_id=? AND mjd_utc=? ORDER BY rowid",
                            ("sample001", "CH3OH 6668", 0)),
            "review": ("SELECT reason,details_json FROM finding WHERE kind=? AND path=?", ("review", "")),
        }
        return {key: [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query, args)]
                for key, (query, args) in queries.items()}


def measure(work, engine, case):
    results = {}
    count = 0
    connect = sqlite3.connect

    def trace(statement):
        nonlocal count
        if statement.lstrip().upper().startswith("SELECT"):
            count += 1

    def traced(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if path != ":memory:":
            db.set_trace_callback(trace)
        return db

    def run(label, function, n=5):
        times, queries = [], []
        for _ in range(n):
            before = count
            start = perf_counter()
            result = function()
            times.append(round((perf_counter() - start) * 1000, 4))
            queries.append(count - before)
        results[label] = dict(ms=times, selects=queries)
        return result

    def cold():
        reader = backend(work, engine)
        reader.read()
        return reader

    with patch.object(sqlite3, "connect", traced):
        reader = run("cold", cold, 1)
        run("warm", reader.read)
        fixed = run("fixed", lambda: reader.read().select(SMALL))
        assert fixed.count == 4
        if case == "catalogue":
            run("first_page", lambda: reader.read().catalogue(), 1)
            run("page", lambda: reader.read().catalogue())
            assert run("search", lambda: reader.read().search("G107.29")) == tuple(LARGE)
            large = run("large", lambda: reader.read().select(LARGE))
            assert large.count == 3612
            run("download", lambda: archive_download.listing(*archive_download.resolve(reader.read(), LARGE)))
        elif case == "open":
            app = create_app(config={"TESTING": True})
            app.extensions["archive_index"] = reader
            client = app.test_client()
            client.get("/")
            with client.session_transaction() as session:
                form = dict(csrf=session["csrf"], dataset_id=LARGE, revision="")
            load, admit = routes.load_dataset, routes.admit
            elapsed = {}

            def timed(name, fn):
                def wrapper(*args, **kwargs):
                    start = perf_counter()
                    result = fn(*args, **kwargs)
                    elapsed[name] = (perf_counter() - start) * 1000
                    return result
                return wrapper

            with patch.object(routes, "admit", timed("admit", admit)), patch.object(
                    routes, "load_dataset", timed("fits", load)):
                assert run("open", lambda: client.post("/archive/open", data=form), 1).status_code == 200
            results["fits_ms"] = elapsed["fits"]
            results["session_ms"] = elapsed["admit"] - elapsed["fits"]
    results["peak_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return results


def concurrent(work):
    # Pause the real publisher between staging and commit. The reader runs on another thread.
    prepare(work, False)
    root, state = work / "fits", work / "state"
    flag = root / "107.29+5.64/m_band/flagged_obs.dat"
    readers = {engine: backend(work, engine) for engine in ("zip", "sqlite")}
    times = {key: dict(during=[], busy=[], after=[]) for key in readers}
    with ThreadPoolExecutor(max_workers=1) as pool:
        for i in range(3):
            flag.write_text("0.fits\n1.fits\n" if not i % 2 else "0.fits\n")
            for key, reader in readers.items():
                def read():
                    start = perf_counter()
                    try:
                        count = reader.read().select(LARGE).excluded_count
                    except sql.store.DatabaseError as exc:
                        if str(exc) != "DB_BUSY":
                            raise
                        count = None
                    return count, round(1000 * (perf_counter() - start), 4)

                module, name = (live, "publish") if key == "zip" else (shadow, "install")
                write = getattr(module, name)

                def staged(*args, **kwargs):
                    result = write(*args, **kwargs)
                    count, elapsed = pool.submit(read).result(timeout=15)
                    if count is None:
                        times[key]["busy"].append(elapsed)
                    else:
                        assert count == 1 + i % 2
                        times[key]["during"].append(elapsed)
                    return result

                with patch.object(module, name, staged):
                    if key == "zip":
                        live.refresh(root, state / "index.zip")
                    else:
                        shadow.build(state, root)
                count, elapsed = read()
                assert count == 2 - i % 2
                times[key]["after"].append(elapsed)
    return dict(sqlite=sqlite3.sqlite_version, reads_ms=times)


def suite(base):
    report = {"sqlite": sqlite3.sqlite_version, "python": sys.version.split()[0], "cases": {}}
    for size, case in (("small", "fixed"), ("full", "fixed"), ("full", "catalogue"), ("full", "open")):
        for engine in ("zip", "sqlite"):
            runs = [json.loads(subprocess.check_output(
                [sys.executable, __file__, str(base / size), engine, case])) for _ in range(3)]
            summary = {}
            for name in runs[0]:
                if isinstance(runs[0][name], dict):
                    values = [t for run in runs for t in run[name]["ms"]]
                    counts = sorted({n for run in runs for n in run[name]["selects"]})
                    summary[name] = dict(n=len(values), median_ms=median(values), selects=counts)
                else:
                    summary[name] = round(median(run[name] for run in runs), 4)
            report["cases"][f"{size}_{engine}_{case}"] = summary
    report["plans"] = plans(backend(base / "full", "sqlite").read())
    return report


if __name__ == "__main__":
    os.umask(0o077)
    base = Path(sys.argv[1]).absolute()
    if len(sys.argv) == 2:
        print(json.dumps(suite(base), indent=2))
    elif sys.argv[2] == "concurrent":
        with TemporaryDirectory(dir=base) as scratch:
            print(json.dumps(concurrent(Path(scratch) / "copy"), indent=2))
    else:
        print(json.dumps(measure(base, *sys.argv[2:])))
