"""Compare Online packets with Desktop 2.20 capture and its independent Astropy fixtures."""

import argparse
import json
from pathlib import Path

import numpy as np
from ncu_salsa_rt4.time_series_analysis import FrequencyGrid, TimeSeries, TimeSeriesSelection, prepare_time_series

from rt4_simple_fits_viewer.api.periodicity import TraceSnapshot, fold_data, search_data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("independent", type=Path)
    parser.add_argument("desktop", type=Path)
    args = parser.parse_args()
    maxima = {"Desktop 2.20": {}, "Desktop 2.20, exact weights": {}, "Astropy": {}}

    def compare(reference, key, actual, expected, tolerance):
        np.testing.assert_array_equal(np.isfinite(actual), np.isfinite(expected))
        finite = np.isfinite(expected)
        delta = float(np.max(np.abs(actual[finite] - expected[finite]), initial=0))
        assert delta <= tolerance, (case.name, reference, key, delta)
        maxima[reference][key] = max(delta, maxima[reference].get(key, 0))

    cases = sorted(args.independent.glob("*/config.tsv"))
    assert len(cases) == 18
    trials = exact_weight_cases = 0
    for config_file in cases:
        case = config_file.parent
        native = args.desktop / case.name
        config = np.loadtxt(config_file)
        lo, hi, weighted, calibrated, fraction, fmin, fmax, count = config[:8]
        source = TimeSeries.from_arrays(*np.loadtxt(case / "source.tsv").T, unit="Jy")
        snapshot = TraceSnapshot(source, tuple(map(str, range(len(source)))), {})
        prepared = prepare_time_series(source, TimeSeriesSelection(lo, hi, bool(weighted), bool(calibrated), fraction))
        grid = FrequencyGrid.from_bounds(fmin, fmax, int(count))
        result = search_data(snapshot, prepared, grid, "reference", {
            "minimum_period_days": 1 / fmax, "maximum_period_days": 1 / fmin, "samples_per_peak": None,
        })
        fold = fold_data(snapshot, prepared, {
            "period_days": float(config[14]), "phase_anchor_mjd": float(config[15]),
            "phase_offset": 0, "search_id": "reference",
        })
        desktop_rows = np.loadtxt(native / "prepared.tsv")
        stored_rms = source.uncertainties[prepared.source_indices]
        for actual, expected in zip((prepared.source_indices, prepared.times, prepared.amplitudes, stored_rms),
                                    desktop_rows[:, :4].T, strict=True):
            np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(prepared.source_indices, np.loadtxt(case / "admitted.tsv")[:, 0])
        compare("Desktop 2.20", "effective_uncertainty", result["effective_uncertainty"], desktop_rows[:, 4], 2e-15)
        compare("Desktop 2.20", "normalized_weight", result["weight"], desktop_rows[:, 5], 2e-15)
        exact_weights = np.array_equal(result["weight"], desktop_rows[:, 5])
        exact_weight_cases += exact_weights

        for reference, directory, folded_file, phase_column in (
            ("Desktop 2.20", native, "folded.tsv", 1), ("Astropy", case, "admitted.tsv", 2),
        ):
            axes = np.loadtxt(directory / "trials.tsv")
            np.testing.assert_array_equal(result["frequency"], axes[:, 0])
            for i, key, tolerance in ((1, "power", 2e-9), (2, "ordinary_window", 2e-9),
                                      (3, "weighted_window", 2e-9), (4, "fap", 2e-8)):
                compare(reference, key, result[key], axes[:, i], tolerance)
                if reference == "Desktop 2.20" and exact_weights:
                    compare("Desktop 2.20, exact weights", key, result[key], axes[:, i], tolerance)
            phases = np.loadtxt(directory / folded_file)[:, phase_column]
            compare(reference, "phase", fold["phase"], phases, 2e-12)
            if reference == "Desktop 2.20" and exact_weights:
                compare("Desktop 2.20, exact weights", "phase", fold["phase"], phases, 2e-12)
        trials += int(count)
    assert exact_weight_cases
    print(json.dumps({"cases": len(cases), "trials": trials, "exact_weight_cases": exact_weight_cases,
                      "maximum_absolute_differences": maxima}, indent=2))


if __name__ == "__main__":
    main()
