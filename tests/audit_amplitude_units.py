"""Read every FITS through SALSA and summarize original declarations against a live ZIP."""

import argparse
import csv
from collections import Counter, defaultdict
from dataclasses import asdict
import json
from pathlib import Path
from zipfile import ZipFile

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum


def inspect(path):
    spectrum = FitsSpectrum(str(path))
    diag = spectrum.unit_diagnostics
    with FITS(str(path), mode="r") as hdus:
        primary, header = (hdus[i].read_header() for i in (0, 1))
        return dict(date=header["DATE-OBS"], alias=header["OBJECT"], transition=header.get("MOLECULE"),
                    software=primary.get("SOFTWARE"), version=primary.get("VERSION"),
                    origin=primary.get("ORIGIN"), instrument=header.get("INSTRUME"),
                    calibration={f"{i} {key}": cards[key] for i, cards in enumerate((primary, header))
                                 for key in cards if "CAL" in key or "GAIN" in key},
                    cards={f"{i} {key}": cards[key] for i, cards in enumerate((primary, header))
                           for key in cards if key.startswith("TUNIT") or key == "BUNIT"},
                    effective=[u.effective for u in spectrum._unit_declarations],
                    sources=[u.source_card for u in spectrum._unit_declarations],
                    diagnostics=asdict(diag), label=diag.label)


def scan(root, records):
    with records.open("x") as stream:
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not path.name.lower().endswith((".fits", ".fit", ".fts", ".fits.gz")):
                continue
            try:
                fields = inspect(path)
            except Exception as exc:
                fields = {"error": str(exc)}
            print(json.dumps(dict(path=path.relative_to(root).as_posix(), **fields)), file=stream)


def summarize(root, index, records, table):
    with ZipFile(index) as archive:
        manifest = json.loads(archive.read("index.json"))
        assert Path(manifest["root"]) == root
        eligible = {entry["path"]: (info["band"], info["transition"])
                    for key, info in manifest["datasets"].items()
                    for entry in json.loads(archive.read(f"datasets/{key}.json"))["observations"]}
        review = {row["path"] for row in json.loads(archive.read("review.json"))["files"]}
    readability = Counter()
    seen = set()
    groups = defaultdict(Counter)
    labels = set()
    collections = defaultdict(set)
    dates = []
    with records.open() as stream:
        for line in stream:
            row = json.loads(line)
            name = row["path"]
            assert name not in seen
            seen.add(name)
            if "error" in row:
                print(name, row["error"])
                readability["unreadable"] += 1
                continue
            readability["readable"] += 1
            date, unit = row["date"], row["label"]
            dates.append(date)
            labels.add(unit)
            folder, band = name.split("/")[:2]
            for key, group in (
                ("year", date[:4]), ("producer", (row["software"], row["version"])),
                ("instrument", (row["origin"], row["instrument"])), ("line", row["transition"]),
                ("band", band), ("alias", row["alias"]), ("directory", folder),
                ("cards", json.dumps(row["cards"], sort_keys=True)),
                ("calibration", json.dumps(row["calibration"], sort_keys=True)),
                ("diagnostics", json.dumps(row["diagnostics"], sort_keys=True)),
                ("effective", tuple(row["effective"])), ("sources", tuple(row["sources"])),
                ("membership", "eligible" if name in eligible else "review"),
                ("detail", (folder, band, row["transition"], row["alias"])),
            ):
                groups[key, group][unit] += 1
            if name in eligible:
                collections[eligible[name]].update(row["effective"])
            if row["cards"]:
                print("Declaration", name, date, row["cards"])
    assert seen == set(eligible) | review
    print(len(seen), min(dates), max(dates), readability)
    for key, group in sorted(groups, key=str):
        if key != "detail":
            print(key, group, dict(groups[key, group]))
    print("Collections by effective units", Counter(tuple(sorted(map(str, v))) for v in collections.values()))
    with table.open("x") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["directory", "band", "MOLECULE", "OBJECT", *sorted(labels), "total"])
        for (key, group), counts in sorted(groups.items(), key=lambda pair: str(pair[0])):
            if key == "detail":
                writer.writerow([*group, *(counts[label] for label in sorted(labels)), counts.total()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "index", "records", "table"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    scan(args.root, args.records)
    summarize(args.root, args.index, args.records, args.table)
