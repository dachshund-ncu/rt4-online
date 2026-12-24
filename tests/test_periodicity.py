"""Exercise the revision-bound snapshot, exclusion audit, and independent refold API."""

from math import hypot

import numpy as np
import pytest

from rt4_online import create_app
from rt4_online.api import routes
from rt4_online.api.periodicity import PeriodicityWorkspace
from rt4_online.datasets import Dataset, ViewerError
from science_response import decode
from test_analysis import manifest
from test_viewer import amended


def series(tmp_path, dates):
    return [amended(tmp_path, name=f"epoch-{i:02}.fits", **{"DATE-OBS": date}) for i, date in enumerate(dates)]


def session_headers(client):
    with client.session_transaction() as browser_session:
        return {"X-CSRF-Token": browser_session["csrf"]}


def snapshot(dataset, values, rms, selection=None):
    return {
        "observation_ids": [row["id"] for row in dataset["observations"]],
        "mjd": [row["mjd"] for row in dataset["observations"]],
        "label": "Collected LHC", "polarization": "LHC", "unit": None,
        "velocity_selection": selection or {"velocity": -9.1}, "amplitude": values, "rms": rms,
    }


def search_request(**overrides):
    return dict({"minimum_period_days": 3.25, "maximum_period_days": 24.5,
                 "samples_per_peak": 5, "weighted": True, "calibration": True, "calibration_fraction": .1}, **overrides)


def test_periodicity_uses_stored_samples_and_rms_and_preserves_exact_mjd_identity(tmp_path, monkeypatch):
    fits = series(tmp_path, [
        "2020-01-01", "2020-01-03", "2020-01-03", "2020-01-03", "2020-01-09",
        "2020-01-14", "2020-01-22", "2020-01-27", "2020-02-02", "2020-02-11",
    ])
    app = create_app(fits, {"TESTING": True})
    client = app.test_client()
    dataset = manifest(client)
    url = dataset["periodicity_url"]
    headers = session_headers(client)
    values = [5., None, 12., 200., -8., 10., 4., 7., -4., 2.]
    stored_rms = [2., .1, 3., 1., 0., None, 4., 6., 3., 1.]
    source = snapshot(dataset, values, stored_rms, {"velocity_min": -10., "velocity_max": -9.})

    def unexpected(*args, **kwargs):
        raise AssertionError("This operation would recompute the source or rerun the search")

    for name in ("velocity_average", "physical_light_curve"):
        monkeypatch.setattr(routes, name, unexpected)
    monkeypatch.setattr(Dataset, "desktop_noise", unexpected)
    assert app.test_client().post(url, json=source, headers=headers).status_code == 404
    assert client.post(url, json=source).status_code == 403
    assert client.post(url, json={**source, "mjd": [0.] * len(values)}, headers=headers).status_code == 400
    assert client.post(url, json={**source, "observation_ids": source["observation_ids"][:-1]}, headers=headers).status_code == 400
    with client.post(url, json=source, headers=headers) as response:
        assert response.status_code == 200 and response.json["defaults"]["samples_per_peak"] == 5
        target = f"{url}/{response.json['snapshot_id']}"
    assert client.post(f"{target}/search", json=search_request(minimum_period_days=.0001), headers=headers).status_code == 400
    with client.post(f"{target}/search", json=search_request(), headers=headers) as response:
        packet = decode(response)
    assert packet["kind"] == "periodicity-search"
    result = packet["data"]
    assert result["provenance"]["velocity_selection"] == source["velocity_selection"]
    assert result["provenance"]["source_type"] == "velocity_average"
    assert result["phase_anchor_mjd"] == source["mjd"][0]
    assert result["rejected"] == [
        {"source_index": 1, "reason": "invalid_amplitude", "duplicate_of": None},
        {"source_index": 3, "reason": "duplicate_mjd", "duplicate_of": 1},
        {"source_index": 5, "reason": "invalid_uncertainty", "duplicate_of": None},
    ]
    used = [0, 2, 4, 6, 7, 8, 9]
    np.testing.assert_array_equal(result["used_index"], used)
    expected_error = np.array([hypot(stored_rms[i], .1 * values[i]) for i in used])
    np.testing.assert_array_equal(result["effective_uncertainty"], expected_error)
    expected_weight = (1 / expected_error ** 2)
    np.testing.assert_allclose(result["weight"], expected_weight / expected_weight.sum(), rtol=2e-15)
    np.testing.assert_array_equal(result["period"], 1 / result["frequency"])
    np.testing.assert_allclose(result["period"][[0, -1]], [24.5, 3.25], rtol=2e-16)
    assert np.isfinite(result["fap"]).any()
    assert not np.array_equal(result["weighted_window"], result["ordinary_window"])

    monkeypatch.setattr(routes, "search_data", unexpected)
    for offset in (0., .25):
        options = {"search_id": result["search_id"], "phase_anchor_mjd": result["phase_anchor_mjd"],
                   "period_days": 7.25, "phase_offset": offset}
        with client.post(f"{target}/fold", json=options, headers=headers) as response:
            fold = decode(response)["data"]
        assert fold["observation_ids"] == source["observation_ids"]
        assert fold["phase_reference_mjd"] == options["phase_anchor_mjd"] + offset * 7.25
        expected_cycles = (np.array(source["mjd"])[used] - fold["phase_reference_mjd"]) / 7.25
        np.testing.assert_allclose(fold["phase"], expected_cycles % 1, atol=1e-14)
    assert client.post(f"{target}/fold", json={**options, "normalize_each_cycle": 1}, headers=headers).status_code == 400
    with client.post(f"{target}/fold", json={**options, "normalize_each_cycle": True}, headers=headers) as response:
        normalized = decode(response)["data"]
    np.testing.assert_array_equal(normalized["phase"], fold["phase"])
    np.testing.assert_array_equal(normalized["cycle_index"], [0, 0, 1, 2, 3, 4, 5])
    np.testing.assert_equal(normalized["normalized_value"], [0., 1., *([np.nan] * 5)])
    np.testing.assert_allclose(normalized["normalized_effective_uncertainty"][:2], expected_error[:2]/7)
    assert client.post(f"{target}/fold", json={**options, "search_id": "stale"}, headers=headers).status_code == 404
    assert client.delete(target, headers=headers).status_code == 204
    assert client.post(f"{target}/fold", json=options, headers=headers).status_code == 404


def test_unweighted_gls_admits_missing_rms_and_four_rows_have_no_fap(tmp_path):
    files = series(tmp_path, ["2020-01-01", "2020-01-03", "2020-01-09", "2020-01-14"])
    client = create_app(files, {"TESTING": True}).test_client()
    dataset = manifest(client)
    url = dataset["periodicity_url"]
    headers = session_headers(client)
    values = snapshot(dataset, [1., 5., -4., 6.], [None, 2., 0., 4.])
    opened = client.post(url, json=values, headers=headers)
    assert opened.json["defaults"] == {"minimum_period_days": 1., "maximum_period_days": 100., "samples_per_peak": 5}
    target = f"{url}/{opened.json['snapshot_id']}/search"
    assert client.post(target, json=search_request(calibration=False), headers=headers).status_code == 400
    with client.post(target, json=search_request(weighted=False), headers=headers) as response:
        result = decode(response)["data"]
    assert result["used_index"].tolist() == [0, 1, 2, 3]
    assert result["rejected"] == []
    np.testing.assert_array_equal(result["weight"], [.25] * 4)
    np.testing.assert_allclose(result["weighted_window"], result["ordinary_window"], atol=1e-15)
    assert np.isnan(result["fap"]).all()
    assert all(peak["fap"] is None for peak in result["peaks"])


def test_superseded_snapshot_cannot_replace_the_newer_snapshot():
    workspace = PeriodicityWorkspace()
    older, current = workspace.begin_snapshot(), workspace.begin_snapshot()
    snapshot = object()
    workspace.replace(current, snapshot)
    with pytest.raises(ViewerError, match="superseded"):
        workspace.replace(older, object())
    workspace.close(older)
    assert workspace.begin_search(current)[0] is snapshot
