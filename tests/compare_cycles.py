"""Optional local RT4-045 audit of exported tables and read-only monitoring data."""

import argparse
from csv import DictReader
import json
from pathlib import Path
import subprocess

from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.time_series_analysis import TimeSeries
import numpy as np

from rt4_online.api.analysis import physical_integration, velocity_average
from rt4_online.api.periodicity import TraceSnapshot, fold_data, prepare, search_data, search_grid
from rt4_online.api.services import physical_light_curve
from rt4_online.datasets import Dataset
from test_cycle_normalization import fixture


def online_csv(node, kind, offset):
    snapshot, rows = fixture(kind)
    prepared = prepare(snapshot.source, calibration=True, fraction=.12)
    fold = fold_data(snapshot, prepared, dict(period_days=10., phase_anchor_mjd=60000., phase_offset=offset,
                     search_id="s", normalize_each_cycle=True))
    state = {
        "source": {"observation_ids": snapshot.observation_ids,
                   **{name: [float(r[key]) for r in rows] for key, name in
                      [("mjd", "mjd"), ("value", "amplitude"), ("sigma", "rms")]}},
        "sampled": {}, "fold": fold,
        "search": {"used_index": prepared.source_indices, "effective_uncertainty": prepared.effective_uncertainties,
                   "weight": prepared.weights, "rejected": [{"source_index": r.source_index, "reason": r.reason,
                       "duplicate_of": r.duplicate_of} for r in prepared.rejected],
                   "provenance": {"first_epoch": 3, "source_type": kind}},
    }
    # Keep IEEE NaNs when handing the actual backend arrays to the browser CSV writer.
    script = Path(__file__).parents[1] / "src/rt4_online/static/scripts/periodicity_export.js"
    command = script.read_text() + "\nconsole.log(periodicityCsv('folded-curve'," + json.dumps(
        state, default=lambda x: x.tolist()) + ", false));"
    text = subprocess.run([node], input=command, text=True, capture_output=True, check=True).stdout
    return [r for r in DictReader(line for line in text.splitlines() if not line.startswith("#")) if r["status"] == "used"]


def compare(directory, node):
    for kind in ("single_velocity", "velocity_average", "velocity_integral"):
        maxima = {}
        count = 0
        for offset in (0., .1, .25, .5, .75, 1.):
            with (directory / f"fixture-{kind}-{int(100*offset)}.csv").open() as stream:
                desktop = list(DictReader(line for line in stream if not line.startswith("#")))
            for a, b in zip(desktop, online_csv(node, kind, offset), strict=True):
                count += 1
                assert a["observation_path"] == b["observation_id"]
                assert int(a["source_snapshot_index"]) == 1 + int(b["source_index"])
                for key in ("observation_number", "cycle_index", "cycle_count", "normalization_status", "normalization_reason"):
                    assert a[key] == b[key]
                for key in ("phase", "cycle_min", "cycle_max", "cycle_range", "effective_uncertainty",
                            "normalized_value", "normalized_stored_uncertainty", "normalized_effective_uncertainty"):
                    x, y = float(a[key]), float(b[key])
                    np.testing.assert_allclose(x, y, rtol=1e-12, atol=1e-12)
                    if np.isfinite(x):
                        maxima[key] = max(maxima.get(key, 0.), abs(x-y))
        print(kind, count, maxima)


def monitor(archive):
    flags = set((archive / "flagged_obs.dat").read_text().splitlines())
    paths = [p for p in sorted(archive.glob("*.fits")) if p.name not in flags]
    observations = sorted(((str(p), FitsSpectrum(str(p))) for p in paths), key=lambda row: row[1].mjd)
    ids, spectra = zip(*observations)
    data = Dataset("monitor", ids, spectra, "Cep A")
    print("Online loaded", len(ids))

    def exercise(name, trace):
        series = TimeSeries.from_arrays([s.mjd for s in spectra], trace["amplitude"]["I"], trace["rms"]["I"])
        snapshot = TraceSnapshot(series, ids, {})
        settings = dict(weighted=True, calibration=True, calibration_fraction=.12,
                        minimum_period_days=100., maximum_period_days=800., samples_per_peak=4.)
        prepared, grid = search_grid(snapshot, settings)
        result = search_data(snapshot, prepared, grid, "s", settings)
        arrays = {key: value.copy() for key, value in result.items() if isinstance(value, np.ndarray)}
        for offset in (0., .1, .25, .5, .75, 1.):
            folded = fold_data(snapshot, prepared, dict(period_days=1828., phase_anchor_mjd=60000.,
                               phase_offset=offset, search_id="s", normalize_each_cycle=True))
            if offset == 0:
                baseline = folded
            else:
                for key in folded:
                    if key.startswith(("cycle_", "normalized_")):
                        np.testing.assert_equal(folded[key], baseline[key])
        for key in arrays:
            np.testing.assert_array_equal(result[key], arrays[key])
        y = folded["normalized_value"]
        print(name, len(y), folded["cycle_summary"], np.nanmin(y), np.nanmax(y))

    exercise("single", physical_light_curve(data, -4.1))
    for lo, hi in [(-4.25, -3.9), (-2.70, -2.25), (-8., 3.)]:
        exercise(f"{lo} average", velocity_average(data, lo, hi))
        exercise(f"{lo} integral", physical_integration(data, 0, len(ids), lo, hi))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path)
    parser.add_argument("--node", default="node")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if args.desktop:
        compare(args.desktop, args.node)
    if args.archive:
        monitor(args.archive)
