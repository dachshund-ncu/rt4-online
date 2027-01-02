"""Condense B5.5 JSONL measurements. Keep raw trials separate from instrumented calls."""

import json
from pathlib import Path
import platform
import pstats
import sqlite3
from statistics import median
import sys


def profile(path):
    selected = {
        "identity", "integrity", "_open", "verify_rows", "_run", "project", "inspect",
        "read_observation", "reconcile", "catalogue", "build_summaries", "projection_hash",
        "diagnose", "rows", "apply", "table_hash", "row_hash", "classify", "inputs",
        "scan", "discovery", "live_flags", "remember", "publish", "__init__", "loads",
    }
    result = {}
    for (name, _, func), (_, calls, own, cumulative, _) in pstats.Stats(str(path)).stats.items():
        if not (("rt4_online/" in name and func in selected) or "sqlite3.Connection" in func
                or "builtins.sorted" in func or func == "loads"):
            continue
        label = f"{Path(name).stem}.{func}"
        result[label] = dict(calls=calls, own_s=round(own, 6), cumulative_s=round(cumulative, 6))
    return result


def summarize(group):
    def distribution(seq):
        values = list(seq)
        return [min(values), median(values), max(values)]

    metrics = ["seconds", "locks", "peak_kib", "reader", "after", "writes", "zip_bytes", "recovery_seconds"]
    result = dict(wall_s=distribution(r["seconds"]["wall"] for r in group),
                  peak_kib=distribution(r["peak_kib"] for r in group),
                  trials=[{k: r[k] for k in metrics if k in r} for r in group])
    if "warm" in group[0]:
        result["warm"] = summarize([r["warm"] for r in group])
    return result


def collect(path):
    for line in path.read_text().splitlines():
        *timed, detail = json.loads(line)
        assert len(timed) == 3 and detail.pop("trial") == "detail"
        engine, case = detail.pop("engine"), detail.pop("case")
        for r in timed:
            for field in ("published", "audited", "digest", "changes", "summaries", "loaded", "reclassified"):
                assert r.get(field) == detail.get(field), (engine, case, field)
        if engine == "zip":
            detail["listing_entries_written"] = detail["scan"]["datasets"] if detail["published"] else 0
        yield case, engine, {**summarize(timed), "instrumented": detail}


def report(folder):
    model = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                 if line.startswith("model name"))
    data = dict(reference="68ed4ddd2dca38695ca996aeca9cd661f1d9da3c", python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                cpu=model, platform=platform.system() + " " + platform.machine(),
                distributions=["min", "median", "max"], lock_order=["capture_s", "publication_s"],
                profile={k: profile(folder / "profile" / (k + ".prof")) for k in ("noop", "add")})
    for size in ("small", "large"):
        results = data[size] = {}
        for case, engine, series in collect(folder / (size + ".jsonl")):
            results.setdefault(case, {})[engine] = series
    data["serial"] = {case: summarize([json.loads(line) for line in
                                       (folder / f"serial-{case}.jsonl").read_text().splitlines()])
                      for case in ("noop", "g107")}
    return data


if __name__ == "__main__":
    print(json.dumps(report(Path(sys.argv[1])), indent=2, allow_nan=False))
