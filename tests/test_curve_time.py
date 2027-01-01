"""Revision-scoped light curve membership through native packets, tables and GLS."""

from csv import DictReader
from io import BytesIO, StringIO
from zipfile import ZipFile

import numpy as np
import pytest

from rt4_online import create_app
from science_response import decode
from test_analysis import bounds, manifest
from test_periodicity import search_request, series, session_headers
from test_viewer import SAMPLES, upload


@pytest.mark.parametrize("operation,endpoint,selection", [
    ("single_velocity", "light_curve_url", {"velocity": -4.1}),
    ("velocity_average", "velocity_average_url", {"velocity_min": -4.25, "velocity_max": -3.9}),
])
def test_amplitude_series(tmp_path, operation, endpoint, selection):
    dates = [f"2020-01-{i:02}T01:23:45.123" for i in [1, 2, 2, 4, 8, 10, 14, 17, 17, 28]]
    app = create_app(series(tmp_path, dates), {"TESTING": True})
    client = app.test_client()
    data = manifest(client)
    url = data[endpoint]
    params = dict(selection, layout="native")
    selected = bounds(data, 1, 8)
    rows = data["observations"][1:9]
    ids = [row["id"] for row in rows]
    times = [row["mjd"] for row in rows]

    def packet(**span):
        with client.get(url, query_string={**params, **span}) as response:
            return decode(response)["data"]

    full = packet()
    subset = packet(**selected)
    assert subset["observation_ids"] == ids
    np.testing.assert_array_equal(subset["mjd"], times)
    assert times[0] == times[1] and times[-1] == times[-2]
    for field in ("amplitude", "rms"):
        for pol in ("I", "V", "LHC", "RHC"):
            np.testing.assert_array_equal(subset[field][pol], full[field][pol][1:9])
    assert packet(**bounds(data, 3, 3))["observation_ids"] == ids[2:3]
    assert app.test_client().get(url, query_string={**params, **selected}).status_code == 404

    table = data["export_urls"]["physical-light"]
    entry = dict(selection, source_type=operation)

    def export(*entries):
        return client.post(table, json=dict(format="csv", selection=entries))

    for invalid in [bounds(data, 8, 1), {"first": ids[0]}, dict(selected, last="foreign")]:
        assert client.get(url, query_string={**params, **invalid}).status_code in (400, 404)
        assert export(dict(entry, observation_range=invalid)).status_code in (400, 404)
    one = dict(entry, observation_range=selected)
    two = dict(entry, observation_range=bounds(data, 3, 6))
    with export(entry) as legacy, export(dict(entry, observation_range=bounds(data, 0, 9))) as explicit:
        assert legacy.data == explicit.data
        assert legacy.headers["Content-Disposition"] == explicit.headers["Content-Disposition"]
    with export(one, two) as response, ZipFile(BytesIO(response.data)) as archive:
        assert len(set(archive.namelist())) == 2
        for item, name in zip([one, two], archive.namelist(), strict=True):
            with export(item) as individual:
                assert individual.data == archive.read(name)
                assert individual.headers["RT4-Noise-Estimator"] == subset["noise_estimator"]
        records = list(DictReader(StringIO(archive.read(archive.namelist()[0]).decode())))
        assert [row["observation_id"] for row in records] == ids
        assert [float(row["MJD_UTC"]) for row in records] == times
        np.testing.assert_array_equal([float(row["I"]) for row in records], subset["amplitude"]["I"])

    source = dict(label="Subset", source_type=operation, unit=subset["amplitude_unit"]["unit"],
                  observation_range=selected, observation_ids=ids, mjd=times, velocity_selection=selection,
                  polarization="I", amplitude=[None, 2, 3, 4, 2, 7, 8, 9], rms=[1] * 8)
    headers = session_headers(client)
    for changes in [dict(observation_ids=ids[::-1]), dict(mjd=times[::-1]), dict(observation_range=bounds(data, 0, 8))]:
        assert client.post(data["periodicity_url"], json={**source, **changes}, headers=headers).status_code == 400
    with client.post(data["periodicity_url"], json=source, headers=headers) as opened:
        search = f"{data['periodicity_url']}/{opened.json['snapshot_id']}/search"
    with client.post(search, json=search_request(), headers=headers) as response:
        result = decode(response)["data"]
    np.testing.assert_array_equal(result["used_index"], [1, 2, 3, 4, 5, 6])
    meta = result["provenance"]
    assert (meta["source_first_mjd"], meta["source_last_mjd"]) == (times[0], times[-1])
    assert (meta["source_observations"], meta["source_available"]) == (8, 7)
    assert meta["observation_range"] == selected
    assert upload(client, *SAMPLES).status_code in (302, 303)
    assert export(one).status_code in (404, 409)
    assert client.get(url, query_string={**params, **selected}).status_code in (404, 409)
