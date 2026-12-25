"""Render paired local JSON Lines captures as a Markdown table."""
import argparse
import json
from pathlib import Path
from statistics import median


def summary(rows, mode):
    selected = [r for r in rows if r.get("mode", r.get("route")) == mode]
    wall = [r.get("wall", r.get("frame")) for r in selected]
    elapsed = f"{median(wall):.3f} ({min(wall):.3f}–{max(wall):.3f})"
    cpu = median(r["cpu"] for r in selected)
    rss, pss = [median(r[k] for r in selected) / 2**20 for k in ("rss", "pss")]
    return len(wall), elapsed, f"{cpu:.2f}", f"{rss:.0f}/{pss:.0f}", median(wall)


def table(root, labels, modes, browser=False):
    for key, name in labels.items():
        filenames = [root / f"{prefix}-{'frame-' if browser else ''}{key}" for prefix in ("base", "new")]
        pair = [[json.loads(line) for line in path.read_text().splitlines()] for path in filenames]
        if not browser:
            assert pair[0][0]["digest"] == pair[1][0]["digest"]
        for mode in modes:
            observations = pair
            if mode == "native":
                observations = [[json.loads(line) for line in (root / f"{prefix}-{key}").read_text().splitlines()]
                                for prefix in ("serial", "adaptive")]
                assert all(rows[0]["digest"] == pair[0][0]["digest"] for rows in observations)
            a, b = [summary(rows, mode) for rows in observations]
            assert a[0] == b[0]
            print(f"| {name} | {mode} | {a[0]} | {a[1]} | {b[1]} | {100*(b[4]/a[4]-1):+.1f}% | "
                  f"{a[2]} → {b[2]} | {a[3]} → {b[3]} |", end="")
            throughput = []
            for prefix, rows in zip(("base", "new"), observations):
                if browser:
                    ingest = (root / f"{prefix}-{key}").read_text().splitlines()
                    samples = next(r["samples"] for r in map(json.loads, ingest) if r.get("mode") == "online")
                    entries = [r for r in rows if r["route"] == mode]
                    rate = median(r["n"] / r["frame"] for r in entries)
                    sample_rate = median(samples / r["frame"] for r in entries)
                else:
                    entries = [r for r in rows if r.get("mode") == mode]
                    rate = median(r["files_s"] for r in entries)
                    sample_rate = median(r["samples_s"] for r in entries)
                throughput.append(f"{rate:.0f}/{sample_rate/1e6:.2f}")
            print(" " + " → ".join(throughput) + " |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    labels = {"small": "32", "medium": "384", "g": "G107", "cep": "Cep A", "mixed": "Mixed", "stress": "Repeated"}
    print("| Set | Route | Runs | Before, s | After, s | Δ wall | CPU s | RSS/PSS MiB | Files/s and Msamples/s |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    if args.browser:
        table(args.root, labels, ("glob", "drop"), browser=True)
    else:
        table(args.root, labels, ("native", "online", "archive"))
