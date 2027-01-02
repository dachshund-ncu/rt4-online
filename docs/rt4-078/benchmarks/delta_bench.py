"""Linux benchmark of isolated B5 changes. The suite creates its own new work directory."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
from itertools import islice
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
from time import monotonic
from unittest.mock import patch

from read_fixture import fixtures
from rt4_online import archive_db as store, archive_live as live, archive_shadow as shadow
from rt4_online import archive_sqlite as sql, molecule, shadow_compare

KEY = [live.dataset_id("sample000", "CH3OH 6668")]


def measure(work, engine):
    state = work / ("full" if engine == "build" else "state")
    root, index = work / "fits", state / "index.zip"
    counts = ctypes.CDLL(None).written_bytes
    counts.restype = ctypes.c_uint64
    times, concurrent = {}, []

    def new_reader():
        return live.LiveArchive(root, index, KEY) if engine == "zip" else sql.SQLiteIndex(state, root, KEY)

    try:
        reader = new_reader()
        reader.read()
    except (store.DatabaseError, live.ArchiveConfigError):
        # The old index can legitimately refuse the changed YAML.
        reader = None
    if engine == "build":
        with store.connection(store.location(state, root)) as db:
            old = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in shadow.TABLES}

    def latency():
        start = monotonic()
        try:
            assert (reader or new_reader()).read().select(KEY)
            status = "ok"
        except live.ArchiveConfigError:
            status = "ArchiveConfigError"
        except store.DatabaseError as exc:
            status = str(exc)
        return dict(status=status, ms=round((monotonic() - start) * 1000, 4))

    with ThreadPoolExecutor(max_workers=1) as pool:
        def probe():
            concurrent.append(pool.submit(latency))

        start = monotonic()
        if engine == "zip":
            audit = {}
            scan, lock = live.scan, live.publication_lock

            def timed_scan(*args, **kwargs):
                before = monotonic()
                result = scan(*args, timings=times, **kwargs)
                times["scan"] = monotonic() - before
                times["discovery"] = times["scan"] - times["classification"] - times["decode"]
                return result

            @contextmanager
            def timed_lock(*args, **kwargs):
                with lock(*args, **kwargs) as parent:
                    before = monotonic()
                    if "scan" in times:
                        probe()
                    yield parent
                    times["publication_lock"] = monotonic() - before

            with live.refresh_lock(index), patch.object(live, "scan", timed_scan), patch.object(
                    live, "publication_lock", timed_lock):
                stats = live.refresh_locked(root, index, audit=audit)
            before = monotonic()
            for _ in molecule.rows(**audit):
                pass
            times["molecule"] = monotonic() - before
            report = dict(published=stats["published"], scan=stats, reclassified=stats["fits_files"],
                          zip_bytes=index.stat().st_size if stats["published"] else 0)
        else:
            verify = shadow.verify_rows

            def staged(*args):
                probe()
                return verify(*args)

            with patch.object(shadow, "verify_rows", staged):
                result = (shadow.build if engine == "build" else shadow.refresh)(state, root)
            times = result["seconds"]
            report = {k: result[k] for k in ("published", "scan", "digest", "reclassified", "history_decoded")}
            report["summaries"] = result.get("summaries", result["rows"].get("dataset_summary", 0))
            if engine == "build":
                report["changes"] = {
                    t: dict(inserted=result["rows"][t] if result["published"] else 0,
                            deleted=old[t] if result["published"] else 0, updated=0) for t in shadow.TABLES}
                change = int(result["published"])
                report["changes"]["generation"] = dict(inserted=change, deleted=change, updated=0)
            else:
                report.update(affected=result["affected"], changes=result["changes"])
            report["writes"] = dict(zip(("database", "journal", "wal"), (counts(i) for i in range(3))))
            assert not result["published"] or sum(report["writes"].values())
        times["wall"] = monotonic() - start
        report.update(seconds={k: round(v, 6) for k, v in times.items()},
                      reader=concurrent[0].result(), after=latency(),
                      peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        assert report["after"]["status"] == "ok"
        return report


def mutations(work):
    from test_archive_collections import variant
    root = work / "fits"
    large = root / "107.29+5.64/m_band"
    small = root / "20.000+1.1/m_band"
    shared = root / "109.871+2.114/m_band"
    source = large / "0.fits"
    yield "noop"
    shutil.copyfile(source, large / "added.fits")
    yield "g107"
    shutil.copyfile(small / "0.fits", small / "extra.fits")
    yield "small"
    variant(root / "11.111+2.2/m_band/first.fits", "external")
    yield "source"
    (large / "added.fits").unlink()
    yield "remove"
    variant(large / "replacement.part", "sample001", 3).replace(large / "10.fits")
    yield "replace"
    (large / "11.fits").rename(large / "renamed.fits")
    yield "rename"
    (large / "nested").mkdir()
    (large / "renamed.fits").rename(large / "nested/moved.fits")
    yield "move"
    (small / "flagged_obs.dat").write_text("0.fits\n0.fits\nextra.fits\n")
    yield "flag"
    (shared / "flagged_obs.dat").write_text("1.fits\nalias.fits\n")
    yield "shared"
    for i in range(100):
        shutil.copyfile(source, large / f"batch{i}.fits")
    yield "batch"
    rules = work / "rules.yaml"
    rules.write_text(rules.read_text().replace("6652518000", "6652518001"))
    yield "registry"
    shutil.copyfile(source, large / "last.fits")
    yield "retry"
    yield "noop2"
    yield "noop3"


def suite(work, counter, action):
    root, state = fixtures(work, action == "large")
    if action != "large":
        from test_archive_collections import variant
        variant(root / "109.871+2.114/m_band/alias.fits", "alias")
    store.initialize(state, root)
    live.refresh(root, state / "index.zip")
    shadow.build(state, root)
    other = work / "full"
    other.mkdir(mode=0o700)
    store.backup(store.location(state, root), other / "db")
    scenarios = mutations(work)
    if action in ("pair", "large"):
        evaluate(work, counter, islice(scenarios, 2))
        if action == "large":
            evaluate(work, counter, ["noop_after_g107"])
    else:
        evaluate(work, counter, scenarios)


def evaluate(work, counter, scenarios):
    root, state = work / "fits", work / "state"
    for case in scenarios:
        print(case, file=sys.stderr, flush=True)
        row = {}
        if case == "retry":
            child = subprocess.run([sys.executable, __file__, work, "interrupt"])
            assert child.returncode == 73
            start = monotonic()
            row["recovered"] = store.recover(state, root)["recovered"]
            row["recovery_seconds"] = monotonic() - start
        for engine in ("zip", "build", "refresh"):
            run = [sys.executable, __file__, work, engine]
            row[engine] = json.loads(subprocess.check_output(run, env=dict(os.environ, LD_PRELOAD=counter)))
        assert row["build"]["digest"] == row["refresh"]["digest"]
        assert shadow_compare.compare(state, root)["status"] == "equivalent"
        print(json.dumps({case: row}), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    work = Path(sys.argv[1]).absolute()
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    action = sys.argv[2]
    if action in ("suite", "pair", "large"):
        suite(work, str(Path(sys.argv[3]).resolve(strict=True)), action)
    elif action == "interrupt":
        from rt4_online.archive_delta import Delta
        apply = Delta.apply

        def stop(self, db):
            db.execute("PRAGMA cache_size=8")
            apply(self, db)
            os._exit(73)

        with patch.object(Delta, "apply", stop):
            shadow.refresh(work / "state", work / "fits")
    elif action in ("zip", "refresh", "build"):
        print(json.dumps(measure(work, action)))
    else:
        raise SystemExit("Expected suite, pair or large")
