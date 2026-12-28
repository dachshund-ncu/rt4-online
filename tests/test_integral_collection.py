"""RT4-044 native integral, mixed exports and subset snapshot regressions."""

from io import BytesIO
from math import sqrt
from zipfile import ZipFile

import numpy as np
from ncu_salsa_rt4 import FitsSpectrum
import pytest

from rt4_online import create_app
from rt4_online.api.analysis import physical_integration, velocity_average
from rt4_online.api.periodicity import trace_snapshot
from rt4_online.datasets import Dataset, ViewerError
from science_response import decode
from test_analysis import bounds, manifest
from test_periodicity import search_request, session_headers
from test_viewer import SAMPLES, amended


def native_dataset(path, axes):
    spectra = []
    for i, axis in enumerate(axes):
        s = FitsSpectrum(str(path))
        s.mjd += i
        s.taper_provenance = "unknown"  # Handmade axes replace the entire native table.
        s.zeroed_edges = 0
        s.velocity_table = v = np.array(axis, dtype=float)
        s.i_tab = np.full_like(v, 2.)
        s.v_tab = v - 2
        s.lhc_tab = np.full_like(v, -3.)
        s.rhc_tab = 2 * v + 1
        spectra.append(s)
    return Dataset("test", tuple(map(str, range(len(axes)))), tuple(spectra), "fixture")


def test_native_integral_and_mean(tmp_path, monkeypatch):
    data = native_dataset(amended(tmp_path, BUNIT="Jy"), [
        [0, 1, 2, 3], [-.5, 0, .5, 1, 1.5], [1.25, 2.75], [3, 4], [4, 5, 6],
    ])
    monkeypatch.setattr(Dataset, "desktop_noise", lambda *_: 1.)
    integral = physical_integration(data, 0, 5, 0., 3.)
    mean = velocity_average(data, 0., 3.)
    assert mean["amplitude_unit"]["unit"] == "Jy" and integral["integrated_unit"] == "Jy km/s"
    np.testing.assert_equal(mean["amplitude"]["I"], [2., 2., 2., 2., np.nan])
    np.testing.assert_equal(integral["channel_count"], [4, 4, 2, 1, 0])
    np.testing.assert_equal(integral["velocity_start"], [0., 0., 1.25, 3., np.nan])
    np.testing.assert_equal(integral["velocity_end"], [3., 1.5, 2.75, 3., np.nan])
    # Antiderivatives of 2, v-2, -3 and 2v+1 evaluated at the actual extreme centers.
    for pol, values in {"I": [6., 3., 3.], "V": [-1.5, -1.875, 0.],
                        "LHC": [-9., -4.5, -4.5], "RHC": [12., 3.75, 7.5]}.items():
        np.testing.assert_equal(integral["amplitude"][pol], [*values, np.nan, np.nan])
        np.testing.assert_allclose(integral["rms"][pol], [sqrt(2.5), sqrt(.625), sqrt(1.125), np.nan, np.nan])
    assert integral["observation_ids"] == list(data.observation_ids)
    np.testing.assert_equal(integral["mjd"], [s.mjd for s in data._spectra])


def test_nonfinite_and_rest_guards(monkeypatch):
    data = native_dataset(SAMPLES[0], [[0, 1, 2], [0, 1, 2]])
    data._spectra[0].i_tab[1] = np.nan
    monkeypatch.setattr(Dataset, "desktop_noise", lambda *_: np.nan)
    result = physical_integration(data, 0, 2, 0., 2.)
    np.testing.assert_equal(result["amplitude"]["I"], [np.nan, 4.])
    assert np.isnan(result["rms"]["I"]).all() and result["integrated_unit"] is None
    data._spectra[1]._rest_frequency_hz += 1e6
    with pytest.raises(ViewerError, match="rest frequencies"):
        physical_integration(data, 0, 2, 0., 2.)


@pytest.mark.parametrize("extension", ["csv", "txt"])
def test_mixed_collection_matches_diagnostics_and_mean(extension):
    client = create_app(SAMPLES, {"TESTING": True}).test_client()
    data = manifest(client)
    v = dict(velocity_min=-5., velocity_max=-3.)
    span = dict(bounds(data, 1, 3), **v)
    integral = dict(span, source_type="velocity_integral")
    mean = dict(v, source_type="velocity_average")
    single = dict(velocity=-4., source_type="single_velocity")

    def export(kind, *entries):
        return client.post(data["export_urls"][kind], json=dict(format=extension, selection=entries, include_iso=True))

    with export("physical-light", single, mean, integral, integral) as response:
        with ZipFile(BytesIO(response.data)) as archive:
            names = archive.namelist()
            assert len(names) == 3 and "_integrated_velocity_" in names[2] and "_epochs_2_to_4" in names[2]
            for name, kind, query in zip(names, ["physical-light", "physical-light", "physical-integrated"],
                                         [dict(velocity=-4.), v, span], strict=True):
                with export(kind, query) as expected:
                    assert archive.read(name) == expected.data
    for invalid in [dict(v, source_type="velocity_integral"), dict(span, source_type="velocity_average"),
                    dict(v, source_type="bad"), dict(integral, velocity_min=9.)]:
        assert export("physical-light", invalid).status_code == 400


def test_subset_validation_and_periodicity(tmp_path):
    files = [amended(tmp_path, name=f"{day}.fits", BUNIT="Jy", **{"DATE-OBS": f"2020-01-{day:02}"})
             for day in range(1, 19, 2)]
    app = create_app(files, {"TESTING": True})
    client = app.test_client()
    data = manifest(client)
    url = data["periodicity_url"]
    headers = session_headers(client)
    rows = data["observations"][1:-1]
    ids = [row["id"] for row in rows]
    body = dict(source_type="velocity_integral", label="Integral V", unit="Jy km/s", polarization="V",
                velocity_selection=dict(velocity_min=-5., velocity_max=-3.), observation_range=bounds(data, 1, 7),
                observation_ids=ids, mjd=[row["mjd"] for row in rows],
                amplitude=[-2., 1., None, 3., -4., 7., 8.], rms=[1., None, None, 2., 1., 1., 2.])

    def submit(**changes):
        return client.post(url, json={**body, **changes}, headers=headers)

    for change in (dict(integration_model="auto"), dict(integration_model="bad"), dict(unit="Jy"), dict(unit=None), dict(source_type="velocity_average"), dict(source_type="unknown"),
                   dict(polarization="Q"), dict(velocity_selection={"velocity": -4}),
                   dict(velocity_selection=dict(velocity_min=1., velocity_max=-1.)),
                   dict(observation_range=bounds(data, 1, 6)), dict(observation_range=bounds(data, 7, 1)),
                   dict(observation_ids=ids[::-1]), dict(observation_ids=ids[:3] + ids[4:]),
                   dict(observation_ids=[ids[0]] * 7), dict(observation_ids=["foreign", *ids[1:]]),
                   dict(mjd=body["mjd"][::-1]), dict(amplitude=[1.]), dict(rms=[1.] * 8)):
        assert submit(**change).status_code == 400, change
    with submit() as response:
        target = f"{url}/{response.json['snapshot_id']}"
    for weighted in (True, False):
        with client.post(target + "/search", json=search_request(weighted=weighted), headers=headers) as response:
            result = decode(response)["data"]
        assert result["observation_ids"] == ids
        provenance = result["provenance"]
        assert provenance["source_type"] == "velocity_integral" and provenance["integrated_unit"] == "Jy km/s"
        assert provenance["observation_range"] == body["observation_range"]
        assert "trapezoidal" in provenance["integration_method"]
        used = [0, 3, 4, 5, 6] if weighted else [0, 1, 3, 4, 5, 6]
        np.testing.assert_equal(result["used_index"], used)
        if weighted:
            np.testing.assert_allclose(result["effective_uncertainty"], np.hypot([1, 2, 1, 1, 2], [.2, .3, .4, .7, .8]))
        options = dict(search_id=result["search_id"], period_days=5., phase_anchor_mjd=rows[0]["mjd"], phase_offset=0.)
        with client.post(target + "/fold", json=options, headers=headers) as response:
            fold = decode(response)["data"]
        assert fold["observation_ids"] == ids
        np.testing.assert_allclose(fold["phase"], (np.array(used) * 2 / 5) % 1)
    assert client.delete(target, headers=headers).status_code == 204


def test_snapshot_rejects_measurements_without_native_support():
    dataset = native_dataset(SAMPLES[0], [[0, 1, 2], [1, 2, 3], [2, 3, 4]])
    body = dict(source_type="velocity_integral", label="Integral", polarization="I", unit=None,
                observation_range=dict(first="0", last="2"), observation_ids=["0", "1", "2"],
                mjd=[float(s.mjd) for s in dataset._spectra], velocity_selection=dict(velocity_min=0., velocity_max=1.),
                amplitude=[-5., None, None], rms=[.3, None, None])
    assert trace_snapshot(dataset, body).observation_ids == dataset.observation_ids
    for field in ("amplitude", "rms"):
        for index in (1, 2):
            fabricated = body[field].copy()
            fabricated[index] = 0.
            with pytest.raises(ViewerError, match="two native channel centers"):
                trace_snapshot(dataset, {**body, field: fabricated})


def test_subset_unit_contract(tmp_path):
    paths = [amended(tmp_path, name="jy.fits", BUNIT="Jy"), SAMPLES[0], amended(tmp_path, name="kelvin.fits", BUNIT="K")]
    data = Dataset("test", ("a", "b", "c"), tuple(FitsSpectrum(str(p)) for p in paths), "fixture")
    body = dict(source_type="velocity_integral", label="Integral", polarization="I", unit=None,
                observation_range=dict(first="a", last="b"), observation_ids=["a", "b"],
                mjd=[float(s.mjd) for s in data._spectra[:2]], velocity_selection=dict(velocity_min=-5., velocity_max=-3.),
                amplitude=[1., 2.], rms=[.3, .4])
    result = trace_snapshot(data, body)
    assert result.provenance["spectral_amplitude_unit"]["status"] == "incomplete"
    assert result.provenance["integrated_unit"] is None
    with pytest.raises(ViewerError, match="unit"):
        trace_snapshot(data, dict(body, unit="Jy km/s"))
    with pytest.raises(ViewerError, match="Conflicting"):
        physical_integration(data, 0, 3, -5., -3.)


@pytest.mark.parametrize("noise,expected_peak_velocity", [(0.4, 1.), (1., np.nan)])
def test_descending_coverage_and_valid_support(monkeypatch, noise, expected_peak_velocity):
    data = native_dataset(SAMPLES[0], [[3, 2, 1, 0], [2, 1], [6, 5]])
    monkeypatch.setattr(Dataset, "desktop_noise", lambda *_: noise)
    data._spectra[1].i_tab[0] = np.nan
    result = physical_integration(data, 0, 3, 1., 3., profile="I")
    assert result["coverage"] == ["covered", "partial", "unavailable"]
    np.testing.assert_equal(result["velocity_start"], [1., 1., np.nan])
    np.testing.assert_equal(result["channel_count"], [3, 2, 0])
    np.testing.assert_equal(result["amplitude"]["I"], [4., np.nan, np.nan])
    np.testing.assert_allclose(result["rms"]["I"], [noise * sqrt(1.5), np.nan, np.nan])
    np.testing.assert_equal(result["profile"]["peak_velocity"][0], expected_peak_velocity)
    mean = velocity_average(data, 1., 3.)
    assert mean["coverage"] == result["coverage"]
    assert mean["amplitude"]["I"][0] == 2.


def test_integral_models_and_export(tmp_path):
    cards = [{}, {"RT4SMTH": "HANN1FULL"}, {"RT4SMTH": "DECIM"}, {"TELESCOP": "Other"}]
    files = [amended(tmp_path, name=f"{day}.fits", BUNIT="Jy", **{"DATE-OBS": f"2020-01-0{day}", **extra})
             for day, extra in enumerate(cards, 1)]
    client = create_app(files, {"TESTING": True}).test_client()
    data = manifest(client)
    span = dict(bounds(data, 0, 3), lower=1010, upper=1019)
    url = data["integration_url"]
    for bad in (dict(integration_model="x"), dict(declared="true"), dict(assumption="yes")):
        assert client.get(url, query_string={**span, **bad}).status_code == 400
    mode = "hanning_single_pass_trapezoid_v1"
    with client.get(url, query_string=dict(span, models=1)) as response:
        auto = decode(response)["data"]
    with client.get(url, query_string=dict(span, integration_model=mode)) as response:
        forced = decode(response)["data"]
    assert auto["smoothing"] == ["rt4_native_pi_hanning_v1", "hanning_single_full_rate", "unsupported", "unknown"]
    for p in ("I", "V", "LHC", "RHC"):
        np.testing.assert_array_equal(auto["amplitude"][p], forced["amplitude"][p])
        a, b = auto["independent"][p], auto["hanning"][p]
        np.testing.assert_allclose(auto["rms"][p], [b[0], b[1], a[2], a[3]])
        np.testing.assert_allclose(forced["rms"][p], [b[0], b[1], a[2], b[3]])
        assert np.isnan(b[2])
    with client.post(data["export_urls"]["integrated"], json=dict(
            selection=[span], format="csv", integration_model=mode)) as response:
        assert b"explicit_assumption" in response.data and b"fallback_unsupported" in response.data
        assert b"rt4_native_pi_hanning_v1" in response.data and b"pi_confirmed_rt4_history" in response.data
    with client.post(data["export_urls"]["integrated"], json=dict(selection=[span], format="csv")) as response:
        assert b"pi_confirmed_rt4_history" in response.data and b"fallback_unknown" in response.data
