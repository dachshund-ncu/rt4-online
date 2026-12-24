"""Shared scalar reference, independent of upstream native grid conventions."""

from csv import DictReader
from pathlib import Path

import numpy as np
import pytest
from ncu_salsa_rt4.time_series_analysis import TimeSeries

from rt4_online.api.periodicity import TraceSnapshot, fold_data, normalize_cycles, prepare


def fixture(kind="single_velocity"):
    with Path(__file__).with_name("cycle_normalization.csv").open() as stream:
        rows = list(DictReader(stream))
    source = TimeSeries.from_arrays(*[[float(row[k]) for row in rows] for k in ("mjd", "value", "sigma")])
    ids = tuple(f"epoch-{i+3}" for i in range(len(rows)))
    return TraceSnapshot(source, ids, {"source_type": kind}), rows


@pytest.mark.parametrize("calibration", [False, True])
def test_signed_cycles(calibration):
    snapshot, rows = fixture()
    prepared = prepare(snapshot.source, calibration=calibration, fraction=.12)
    indices = prepared.source_indices
    np.testing.assert_array_equal(indices, [i for i, r in enumerate(rows) if r["cycle"] != "nan"])
    for offset in (0., .1, .25, .5, .75, 1.):
        result = fold_data(snapshot, prepared, dict(period_days=10., phase_anchor_mjd=60000.,
                           phase_offset=offset, search_id="s", normalize_each_cycle=True))
        assert result["cycle_summary"] == dict(represented=8, normalized=6, observations=17, singleton=1, constant=1)
        np.testing.assert_array_equal(result["cycle_index"], [int(rows[i]["cycle"]) for i in indices])
        np.testing.assert_allclose(result["normalized_value"], [float(rows[i]["normalized"]) for i in indices],
                                   rtol=1e-12, atol=1e-12)
        for i, k in enumerate(result["cycle_index"]):
            group = [float(r["value"]) for r in rows if r["cycle"] == str(k)]
            assert (result["cycle_min"][i], result["cycle_max"][i], result["cycle_count"][i]) == (
                min(group), max(group), len(group))
            span = max(group) - min(group)
            for name, sigma in [("stored", prepared.input_uncertainties[i]),
                                ("effective", prepared.effective_uncertainties[i])]:
                np.testing.assert_equal(result[f"normalized_{name}_uncertainty"][i], sigma/span if span else np.nan)
        np.testing.assert_allclose(result["normalized_stored_uncertainty"][9:12], [.05, .1, .2])
        if offset == 0:
            baseline = result
        else:
            for field in result:
                if field.startswith(("cycle_", "normalized_")):
                    np.testing.assert_equal(result[field], baseline[field])


def test_noninteger_boundaries_and_missing_uncertainties():
    t = 60000 + 2.3
    source = TimeSeries.from_arrays([60000, np.nextafter(t, 0), t, np.nextafter(t, np.inf)], [0, -1, 1, 2])
    p = prepare(source, weighted=False)
    result = normalize_cycles(p, 2.3, 60000.)
    np.testing.assert_array_equal(result["cycle_index"], [0, 0, 1, 1])
    np.testing.assert_array_equal(result["normalized_value"], [1, 0, 0, 1])
    assert np.isnan(result["normalized_stored_uncertainty"]).all()
    for period in (0., -1., 1e-30, np.nan, np.inf):
        with pytest.raises(ValueError):
            normalize_cycles(p, period, 60000.)
