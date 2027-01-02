"""Materialized live catalogue. No archive access or observation decoding."""

from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from .archive import ArchiveSummary, FILENAME_MISMATCH, SourcePosition, archive_summary
from .archive_pilot import dataset_id
from .archive_schema import DatabaseError


@dataclass(frozen=True)
class Summary:
    """Only fields needed by the catalogue, including the alias filter payload."""

    source_label: str
    transition_label: str
    location: tuple
    upload_folder: Path
    summary: ArchiveSummary
    count: int
    excluded_count: int
    filename_mismatches: int
    molecule_mismatches: int
    first: float
    dates: tuple
    display_label: None = None

    @property
    def collection_key(self):
        return *self.location, self.transition_label

    def filter_summary(self):
        return dict(count=self.count, excluded=self.excluded_count, first=self.first,
                    filename_mismatches=self.filename_mismatches, molecule_mismatches=self.molecule_mismatches,
                    dates=list(self.dates), summary=self.summary)


def build_summaries(entries, ids):
    """Project just the requested validated, ordered datasets with verified physical masks."""
    result = {}
    for key in ids:
        entry = entries[key]
        rows = entry["observations"]
        line = entry["transition"]
        folders = {Path(row["path"]).parent for row in rows}
        location = tuple(rows[0]["path"].split("/")[:2])
        result[key] = Summary(
            entry["object"], line, location, folders.pop() if len(folders) == 1 else Path(*location),
            archive_summary(entry, {}), len(rows), entry.get("excluded_count", 0),
            sum(FILENAME_MISMATCH in r.get("warnings", ()) and r.get("filename_label") is not None
                for r in rows),
            sum(r["header"]["MOLECULE"] != line for r in rows),
            float(rows[0]["mjd_utc"]), tuple(float(r["mjd_utc"]) for r in reversed(rows[-5:])))
    return result


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def pack(key, item):
    info = item.summary
    details = canonical(dict(
        dates=item.dates, recent=info.recent, aliases=info.aliases, catalogue_ids=info.catalogue_ids,
        coordinates=[((p.ra, p.dec, p.frame, p.equinox), n) for p, n in info.coordinates],
        frequencies_hz=info.frequencies_hz, telescopes=info.telescopes, instruments=info.instruments))
    row = (key, item.count, item.excluded_count, item.filename_mismatches, item.molecule_mismatches,
           item.first, item.dates[0], info.first_utc, str(item.upload_folder), info.molecule, details)
    return digest(item.source_label, item.transition_label, *item.location, row), row


def digest(label, line, folder, band, row):
    data = canonical(("catalogue-v1", label, line, folder, band, row))
    return sha256(data.encode("ascii")).hexdigest()


# LEFT JOIN keeps a missing summary visible even when the enabled list includes unknown IDs.
CATALOGUE = """SELECT d.dataset_id,d.fits_object,d.line_id,d.directory,d.band_id,d.summary_digest,s.*
               FROM dataset d LEFT JOIN dataset_summary s USING(dataset_id)"""
ORPHAN = """SELECT 1 FROM dataset_summary s WHERE s.dataset_id NOT IN (SELECT dataset_id FROM dataset)"""


def check(value):
    if not value:
        raise DatabaseError("DB_SUMMARY_INVALID")


def strings(values):
    check(isinstance(values, list) and all(isinstance(s, str) and s.strip() for s in values))
    return tuple(values)


def unpack(record):
    key, label, line, folder, band, expected, *row = record
    if row[0] is None:
        raise DatabaseError("DB_SUMMARY_MISSING")
    try:
        _, count, excluded, filename, molecule_count, first, last, utc, upload, molecule, raw = row
        check(key == row[0] == dataset_id(label, line))
        check(expected == digest(label, line, folder, band, row))
        check(count > 0 and all(0 <= n <= count for n in (excluded, filename, molecule_count)))
        check(utc.strip() and (molecule is None or molecule.strip()))
        path = Path(upload)
        check(path.parts[:2] == (folder, band) and not path.is_absolute() and ".." not in path.parts)
        data = json.loads(raw)
        dates = tuple(data["dates"])
        recent = tuple(strings(pair) for pair in data["recent"])
        check(len(dates) == len(recent) == min(count, 5) and all(len(pair) == 2 for pair in recent))
        check(all(Path(name).name == name for _, name in recent))
        check(all(type(t) is float and isfinite(t) for t in dates) and isfinite(first))
        check(last == dates[0] and tuple(sorted(dates, reverse=True)) == dates and first <= dates[-1])
        if count <= 5:
            check(first == dates[-1] and utc == recent[-1][0])
        coords = []
        for values, n in data["coordinates"]:
            check(isinstance(values, list) and len(values) == 4 and type(n) is int and 0 < n <= count)
            check(all(v is None or isinstance(v, str) for v in values))
            coords.append((SourcePosition(*values), n))
        check(count <= sum(n for _, n in coords) <= 2 * count and len(dict(coords)) == len(coords))
        frequencies = tuple(data["frequencies_hz"])
        check(all(type(hz) in (float, int) and isfinite(hz) and hz > 0 for hz in frequencies))
        check(frequencies == tuple(sorted(set(frequencies))))
        info = ArchiveSummary(strings(data["aliases"]), strings(data["catalogue_ids"]), tuple(coords),
                              molecule, frequencies, strings(data["telescopes"]), strings(data["instruments"]),
                              utc, recent)
        item = Summary(label, line, (folder, band), path, info, count, excluded, filename, molecule_count,
                       first, dates)
        check(pack(key, item)[1] == tuple(row))
        return item
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError) as exc:
        raise DatabaseError("DB_SUMMARY_INVALID") from exc
