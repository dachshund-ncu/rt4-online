"""Contracts for circular transport, signed profile diagnostics and profile snapshots."""
from csv import DictReader
from io import BytesIO, StringIO
from zipfile import ZipFile

import numpy as np
import pytest

from rt4_online import create_app
from rt4_online.api import analysis
from rt4_online.api.analysis import PROFILE_FIELDS, physical_integration
from ncu_salsa_rt4.profile import feature_diagnostics
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.datasets import Dataset
from science_response import decode
from test_analysis import bounds, manifest
from test_integral_collection import native_dataset
from test_periodicity import search_request, series, session_headers
from test_viewer import SAMPLES


@pytest.mark.parametrize("values,expected", [
    ([0, 2, 4, 1, 0], [13/7, 5/3, 2]),
    ([0, -1, 4, 0, 0], [7/3, .9, 2]),
    ([2, 2, 2], [1, np.nan, 0]),
    ([0, 0, 0], [np.nan, np.nan, 0]),
    ([-1, 0, 1], [np.nan, np.nan, 2]),
    ([-4, -2, -4], [1, np.nan, 1]),
    ([0, 4, 3, 4, 0], [2, 3, 1]),
    ([0, 2, 2, 4, 2, 2, 0], [3, 2, 3]),
    ([0, 4, 3], [14/11, np.nan, 1]),
    ([0, np.nan, 4, 0], [np.nan, np.nan, 2]),
    ([np.nan, 0, 4, 0], [np.nan, 1, 2]),
    ([np.inf, -1, -2], [np.nan, np.nan, 1]),
    ([np.nan, np.nan], [np.nan, np.nan, np.nan]),
    ([0], [np.nan, np.nan, 0]),
    ([], [np.nan, np.nan, np.nan]),
])
def test_desktop_profiles(values, expected):
    for step in (1, -1):
        axis = np.arange(len(values))[::step]
        np.testing.assert_allclose(feature_diagnostics(axis, values[::step]), expected, atol=1e-14)


def test_native_profiles_and_circular_sign(monkeypatch):
    data = native_dataset(SAMPLES[0], [range(5), [0, 1, 4], [4, 5, 6], [5, 6], range(5)])
    monkeypatch.setattr(Dataset, "desktop_noise", lambda *_: 1.)
    s, irregular, _, _, reference = data._spectra
    reference.i_tab = np.array([0, 2, 4, 1, 0], dtype=np.float32)
    irregular.v_tab = np.array([0, 2, 0])
    s.lhc_tab = np.array([0, 20, 2, 0, 0], dtype=np.float32)
    s.rhc_tab = np.array([0, 18, 10, 0, 0], dtype=np.float32)
    s.v_tab = (s.rhc_tab - s.lhc_tab) / 2
    for pol in ("LHC", "RHC"):
        part = physical_integration(data, 0, 1, 0., 4., profile=pol)
        assert part["profile"]["peak_velocity"][0] == 1
    result = physical_integration(data, 0, 4, 0., 4., profile="V")
    np.testing.assert_equal(result["channel_count"], [5, 3, 1, 0])
    np.testing.assert_equal(result["amplitude"]["V"], [3, 4, np.nan, np.nan])
    np.testing.assert_allclose(result["profile"]["velocity_centroid"], [7/3, 1, np.nan, np.nan])
    np.testing.assert_allclose(result["profile"]["fwhm"], [.9, 2, np.nan, np.nan])
    np.testing.assert_equal(result["profile"]["peak_velocity"], [2, 1, 4, np.nan])
    assert physical_integration(data, 4, 5, 0., 4.)["amplitude"]["I"][0] == 7


def test_circular_and_selected_measurement_packets():
    app = create_app(SAMPLES, {"TESTING": True})
    client = app.test_client()
    data = manifest(client)
    span = bounds(data, 1, 3)
    interval = dict(velocity_min=-8., velocity_max=3.)
    urls = data["dynamic_url"], data["observations"][0]["spectrum_url"], data["light_curve_url"]

    def get(url, **options):
        with client.get(url, query_string=options) as response:
            return decode(response)["data"]

    for url, params in zip(urls, [dict(layout="native"), {}, dict(layout="native", velocity=-3.)]):
        result = get(url, **params, transport="circular")
        assert set(result["amplitude"]) == {"LHC", "RHC"}
        assert result["stokes_bytes"] == [4] * (1 if url == urls[1] else 5)
        for pol in SAMPLE_ARRAYS:
            legacy = get(url, **params, pol=pol)
            if pol in result["amplitude"]:
                expected = legacy["amplitude"] if url == urls[0] else legacy["amplitude"][pol]
                np.testing.assert_equal(result["amplitude"][pol], expected)
            if url == urls[0]:
                np.testing.assert_equal(result["velocity"], legacy["velocity"])
                np.testing.assert_equal(result["color_rms"][pol], legacy["color_rms"])
            elif url == urls[2]:
                np.testing.assert_equal(result["rms"][pol], legacy["rms"][pol])
    for key, params in [("average_url", span), ("velocity_average_url", interval),
                        ("integration_url", {**span, **interval})]:
        url = data[key]
        full = get(url, **params)
        assert "profile" not in full
        for pol in SAMPLE_ARRAYS:
            opts = {"profile": pol} if key == "integration_url" else {}
            selected = get(url, **params, result_pol=pol, **opts)
            assert list(selected["amplitude"]) == [pol]
            np.testing.assert_equal(selected["amplitude"][pol], full["amplitude"][pol])
            for name in SAMPLE_ARRAYS:
                np.testing.assert_equal(selected["rms"][name], full["rms"][name])
            if opts:
                assert selected["profile_pol"] == pol and selected["profile_unit"] == "km/s"
                assert selected["profile_method"] == ("signed_v" if pol == "V" else "native_positive_peak_ge_5sigma")
                assert list(selected["profile"]) == [*PROFILE_FIELDS, "peak_flux", "noise"]
                assert selected["observation_ids"] == full["observation_ids"]
    assert client.get(url, query_string=dict(**span, **interval, profile="I", result_pol="V")).status_code == 400
    assert app.test_client().get(url, query_string=dict(**span, **interval, profile="V")).status_code == 404


@pytest.mark.parametrize("fmt", ["txt", "csv"])
def test_profile_export_shares_calculation(monkeypatch, fmt):
    client = create_app(SAMPLES, {"TESTING": True}).test_client()
    data = manifest(client)
    span = dict(bounds(data, 1, 3), velocity_min=-8., velocity_max=3.)
    with client.get(data["integration_url"], query_string=dict(**span, profile="V")) as response:
        packet = decode(response)["data"]
    calls = []
    compute = analysis.profile_rows

    def counted(*args):
        calls.append(len(args[0]))
        return compute(*args)

    monkeypatch.setattr(analysis, "profile_rows", counted)
    entries = [dict(span, source_type=op, polarization="V") for op in PROFILE_FIELDS]

    def export(items):
        with client.post(data["export_urls"]["physical-light"], json=dict(selection=items, format=fmt)) as response:
            assert response.status_code == 200
            assert response.headers["RT4-Noise-Estimator"] == packet["noise_estimator"]
            return response.data

    with ZipFile(BytesIO(export(entries + [dict(span, source_type="velocity_integral")]))) as archive:
        assert calls == [3] and len(set(archive.namelist())) == 4
        for entry, name in zip(entries, archive.namelist()):
            op = entry["source_type"]
            assert op in name and "_V_" in name and "epochs_2_to_4" in name
            assert archive.read(name) == export([entry])
            lines = archive.read(name).decode().splitlines()
            rows = DictReader(StringIO("\n".join(lines[1:])[2:]), delimiter="\t") if fmt == "txt" else DictReader(lines)
            for i, row in enumerate(rows):
                assert row["observation_id"] == packet["observation_ids"][i]
                assert float(row["MJD_UTC"]) == packet["mjd"][i]
                assert row["value_unit"] == "km/s" and row["uncertainty_model"] == "unavailable"
                assert row["profile_status"] == packet["profile_status"][i]
                np.testing.assert_equal(float(row["peak_flux"]), packet["profile"]["peak_flux"][i])
                np.testing.assert_equal(float(row[op]), packet["profile"][op][i])


@pytest.mark.parametrize("op", PROFILE_FIELDS)
def test_diagnostic_snapshot_unweighted_only(tmp_path, op):
    paths = series(tmp_path, [f"2020-01-{i:02}" for i in [1, 2, 3, 3, 6, 8, 11, 18, 22, 24]])
    client = create_app(paths, {"TESTING": True}).test_client()
    data = manifest(client)
    headers = session_headers(client)
    rows = data["observations"][1:-1]
    with client.get(rows[0]["spectrum_url"]) as response:
        axis = decode(response)["data"]["velocity"]
    values = [float(axis[100 + i]) if op == "peak_velocity" else i / 10 for i in range(len(rows))]
    values[4] = None
    source = dict(observation_ids=[o["id"] for o in rows], mjd=[o["mjd"] for o in rows],
                  source_type=op, polarization="V", unit="km/s", label=op, observation_range=bounds(data, 1, 8),
                  velocity_selection=dict(velocity_min=float(axis[90]), velocity_max=float(axis[120])),
                  amplitude=values, rms=[None] * len(rows))
    url = data["periodicity_url"]
    for change in (dict(rms=[0.] * 8), dict(unit="Jy"), dict(observation_range=bounds(data, 0, 8)),
                   dict(velocity_selection=dict(velocity_min=1000., velocity_max=2000.)), dict(calibration=True)):
        assert client.post(url, json={**source, **change}, headers=headers).status_code == 400
    with client.post(url, json=source, headers=headers) as response:
        target = url + "/" + response.json["snapshot_id"]
    for w, c in ((True, False), (False, True), (False, False)):
        with client.post(target + "/search", json=search_request(weighted=w, calibration=c), headers=headers) as response:
            if w or c:
                assert response.status_code == 400
                continue
            result = decode(response)["data"]
    assert result["provenance"]["uncertainty_model"] == "unavailable"
    assert np.isnan(result["effective_uncertainty"]).all()
    assert [r["reason"] for r in result["rejected"]] == ["duplicate_mjd", "invalid_amplitude"]
    params = dict(search_id=result["search_id"], period_days=6., phase_anchor_mjd=source["mjd"][0],
                  phase_offset=0., normalize_each_cycle=True)
    with client.post(target + "/fold", json=params, headers=headers) as response:
        fold = decode(response)["data"]
    assert np.isnan(fold["normalized_stored_uncertainty"]).all()
    assert np.isnan(fold["normalized_effective_uncertainty"]).all()


def test_profile_only_reuses_cached_noise_without_flux(monkeypatch):
    client = create_app(SAMPLES, {"TESTING": True}).test_client()
    data = manifest(client)
    params = dict(bounds(data, 0, 3), velocity_min=-8., velocity_max=3., profile="V")
    with client.get(data["integration_url"], query_string=params) as response:
        original = decode(response)["data"]

    def unexpected(*args):
        pytest.fail("Profile-only request calculated noise or SALSA flux")

    monkeypatch.setattr("ncu_salsa_rt4.fits_spectrum.clipped_noise", unexpected)
    from ncu_salsa_rt4 import FitsSpectrum
    monkeypatch.setattr(FitsSpectrum, "get_integrated_flux_density", unexpected)
    with client.get(data["integration_url"], query_string=dict(params, profile_only=1)) as response:
        packet = decode(response)
    assert packet["kind"] == "physical-profile"
    assert packet["data"]["noise_estimator"] == original["noise_estimator"]
    assert not {"amplitude", "rms"}.intersection(packet["data"])
    for op in PROFILE_FIELDS:
        np.testing.assert_equal(packet["data"]["profile"][op], original["profile"][op])


def test_legacy_circle_noise_and_stale_map():
    from ncu_salsa_rt4.noise import LEGACY_DESKTOP_RMS
    from test_viewer import upload
    client = create_app(config={"TESTING": True}).test_client()
    assert upload(client, *SAMPLES, noise_estimator=LEGACY_DESKTOP_RMS).status_code == 303
    data = manifest(client)
    query = dict(layout="native", transport="circular")
    with client.get(data["dynamic_url"], query_string=query) as response:
        packet = decode(response)["data"]
    with client.get(data["light_curve_url"], query_string=dict(layout="native", velocity=-3)) as response:
        cut = decode(response)["data"]
    assert packet["noise_estimator"] == LEGACY_DESKTOP_RMS
    assert packet["channel_noise"]["noise_estimator"] == cut["noise_estimator"]
    for pol in SAMPLE_ARRAYS:
        with client.get(data["dynamic_url"], query_string=dict(layout="native", pol=pol)) as response:
            original = decode(response)["data"]
        np.testing.assert_equal(packet["color_rms"][pol], original["color_rms"])
        np.testing.assert_equal(packet["rms"][pol], cut["rms"][pol])
    assert upload(client, SAMPLES[0]).status_code == 303
    assert client.get(data["dynamic_url"], query_string=query).status_code in (404, 409)


@pytest.mark.parametrize("pol,peak,rms,status", [
    ("I", 4.99, 1, "below_5sigma"), ("LHC", 5, 1, "detected"),
    ("RHC", 5.01, 1, "detected"), ("I", 0, 0, "zero_signal"),
    ("I", 3, np.nan, "missing_rms"), ("V", -2, 3, "signed_v"),
])
def test_detection_with_signed_maximum(pol, peak, rms, status):
    from rt4_online.api.analysis import measured_feature
    for direction in (1, -1):
        axis = np.arange(3.)[::direction]
        values = np.array([0., peak, 0.])[::direction]
        result, height, reason = measured_feature(axis, values, rms, pol)
        assert reason == status and height == max(peak, 0)
        if status == "signed_v":
            np.testing.assert_equal(result, [1., np.nan, 0.])
        elif status == "detected":
            np.testing.assert_equal(result, [1., 1., 1.])
        else:
            assert np.isnan(result).all()


def test_single_channel_integral_is_unavailable():
    client = create_app(SAMPLES, {"TESTING": True}).test_client()
    data = manifest(client)
    params = dict(bounds(data, 0, 3), lower=25, upper=25)
    with client.get(data["integration_url"], query_string=params) as response:
        result = decode(response)["data"]
    assert result["sampled_channels"] == [25, 25]
    for field in ("amplitude", "rms"):
        for values in result[field].values():
            assert len(values) == 4 and np.isnan(values).all()


@pytest.mark.parametrize("pol", ["I", "LHC", "RHC", "V"])
def test_profile_eligibility_and_export(pol):
    from rt4_online.api.exports import profile_table

    cases = [
        ([0, 0, 0], 0, "zero_signal"),
        ([-1, 0, -2], 0, "zero_signal"),
        ([-1, 0, -2], 1, "below_5sigma"),
        ([-2, -1, -2], 0, "below_5sigma"),
        ([0, 1, 0], 0, "detected"),
        ([0, 5, 0], 1, "detected"),
        ([0, 4.99, 0], 1, "below_5sigma"),
        ([0, 5.01, 0], 1, "detected"),
        ([0, 1, 0], np.nan, "missing_rms"),
        ([0, 1, 0], -1, "missing_rms"),
        ([np.nan]*3, 0, "unavailable"),
    ]
    data = native_dataset(SAMPLES[0], [range(3)] * len(cases))
    for s, (values, rms, _) in zip(data._spectra, cases):
        setattr(s, SAMPLE_ARRAYS[pol], np.array(values, dtype=float))
        s.rmsIhc = s.rmsLhc = s.rmsRhc = s.rmsVhc = rms
    result = physical_integration(data, 0, len(cases), 0., 2., profile=pol)
    for field in PROFILE_FIELDS:
        _, csv = profile_table(data, 0, len(cases), result, field, "csv", ",", False)
        for i, (row, (values, rms, status)) in enumerate(zip(DictReader(StringIO(csv)), cases, strict=True)):
            if pol == "V" and status in ("zero_signal", "below_5sigma", "detected") and any(values):
                status = "signed_v"
            assert row["profile_method"] == ("signed_v" if pol == "V" else "native_positive_peak_ge_5sigma")
            assert row["profile_status"] == result["profile_status"][i] == status
            assert row["observation_id"] == data.observation_ids[i]
            np.testing.assert_equal(float(row["peak_flux"]), max(values))
            np.testing.assert_equal(result["amplitude"][pol][i], np.trapezoid(values))
            expected = (1., 1., 1.) if values[1] > 0 else (
                (4/3 if values[1] == 0 else 1.), np.nan, 1.)
            target = expected[PROFILE_FIELDS.index(field)] if status in ("signed_v", "detected") else np.nan
            np.testing.assert_equal(result["profile"][field][i], target)
            np.testing.assert_equal(float(row[field]), target)


def test_single_unsmoothed_center_passes_without_width_or_centroid():
    for pol in ("I", "LHC", "RHC"):
        for spacing in (.001, 10.):
            values, peak, status = analysis.measured_feature(
                np.array([-spacing, 0., spacing]), np.array([0., 5., 0.]), 1., pol)
            assert status == "detected" and peak == 5.
            np.testing.assert_equal(values, [0., spacing, 0.])
        values, _, status = analysis.measured_feature(np.array([10.]), np.array([5.]), 1., pol)
        assert status == "detected"
        np.testing.assert_equal(values, [np.nan, np.nan, 10.])


@pytest.mark.parametrize("pol", SAMPLE_ARRAYS)
def test_experimental_intervals_preserve_native_measurements(pol):
    client = create_app(SAMPLES, {"TESTING": True}).test_client()
    data = manifest(client)
    url = data["integration_url"]
    request = dict(**bounds(data, 1, 3), velocity_min=-8., velocity_max=3., profile=pol)
    with client.get(url, query_string={**request, "profile_only": 1}) as response:
        original = decode(response)["data"]
    for field in PROFILE_FIELDS:
        options = dict(**request, interval=field, method="observed_perturbation_v1", draws=256,
                       seed=69, level=.6827, integration_model="auto")
        def fetch(arguments):
            with client.get(url, query_string=arguments) as response:
                packet = decode(response)
                assert packet["kind"] == "profile-interval"
                return packet["data"]
        result = fetch(options)
        np.testing.assert_equal(result["value"], original["profile"][field])
        assert result["observation_ids"] == original["observation_ids"]
        assert np.all(result["valid"] <= result["detections"])
        assert "amplitude" not in result
        if field == "peak_velocity":
            assert result["peak_count"].sum() == result["detections"].sum()
        single = fetch({**options, "first": result["observation_ids"][-1]})
        np.testing.assert_equal(result["lower"][-1:], single["lower"])
        if field == "velocity_centroid":
            fast = fetch({**options, "method": "delta_fieller_v1", "draws": 0})
            np.testing.assert_equal(fast["value"],result["value"])
            assert fast["condition"] == "gaussian_moments"
        for bad in [dict(level=.9),dict(draws=999999),dict(seed=-1),dict(profile="all"),
                    dict(method="default"),dict(velocity_min="nan"),dict(assumption=1)]:
            assert client.get(url,query_string={**options,**bad}).status_code==400


@pytest.mark.parametrize("pol", ["I", "V"])
@pytest.mark.parametrize("model", ["independent_trapezoid_v1", "hanning_single_pass_trapezoid_v1"])
def test_profile_zero_innovations(monkeypatch, pol, model):
    from ncu_salsa_rt4 import profile_uncertainty as engine
    from rt4_online.api.profile_intervals import intervals

    cases = [[0, 5, 0], [0, 4.99, 0], [0, 8, 7, 9, 7, 6, 0], [0, 20, 0, 20, 0],
             [0, 6, 8], [0, np.nan, 9, 0], [0, -1, 2, -3, 0], [0, 0, 0]]
    axes = [np.linspace(-1, 1, len(row))[::(-1 if i % 2 else 1)] for i, row in enumerate(cases)]
    data = native_dataset(SAMPLES[0], [[-2 * np.sign(x[-1]), *x, 2 * np.sign(x[-1])] for x in axes])
    for s, row in zip(data._spectra, cases, strict=True):
        setattr(s, SAMPLE_ARRAYS[pol], np.array([100., *row, 101.]))
        s.rmsIhc = s.rmsVhc = 1.
        s.zeroed_edges = 2
    original = physical_integration(data, 0, len(cases), -1., 1., profile=pol)
    gaussian, measure = engine.gaussian, engine.measure
    calls = []

    def zero(rng, n, length, hann):
        assert hann == model.startswith("hanning")
        return gaussian(rng, n, length, hann) * 0

    def trace(x, rows, rms, signed):
        assert rms == 1 and signed == (pol == "V")
        values = measure(x, rows, rms, signed)
        if len(rows) == 1:
            calls.append(values)
        else:
            assert len(rows) == 32
            for sample, reference in zip(values, calls[-1], strict=True):
                np.testing.assert_equal(sample, np.repeat(reference, 32))
                np.testing.assert_equal(np.median(sample), reference[0])
        return values

    monkeypatch.setattr(engine, "gaussian", zero)
    monkeypatch.setattr(engine, "measure", trace)
    for field in PROFILE_FIELDS:
        calls.clear()
        result = intervals(data, 0, len(cases), pol=pol, parameter=field, method=engine.PERTURB,
                           level=.9545, seed=69, draws=32, lower=-1., upper=1., model=model)
        assert len(calls) == len(cases)
        expected = original["profile"][field]
        for key in ("value", "lower", "upper"):
            np.testing.assert_equal(result[key], expected)
        np.testing.assert_equal(result["valid"], 32 * np.isfinite(expected))
        np.testing.assert_equal(result["detections"], 32 * np.isfinite(original["profile"]["peak_velocity"]))
