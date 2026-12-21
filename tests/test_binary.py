from astropy.io import fits
from ncu_salsa_rt4 import FitsCube, FitsSpectrum
from ncu_salsa_rt4.noise import POOLED_NOISE
import numpy as np
import pytest

from rt4_simple_fits_viewer import create_app
from rt4_simple_fits_viewer.api.binary import ARRAY_MEDIA_TYPE
from rt4_simple_fits_viewer.resources import MiB

from science_response import decode, read_science
from rt4_simple_fits_viewer.api.desktop import spectral_rms
from rt4_simple_fits_viewer.api.services import SAMPLE_ARRAYS

from test_viewer import SAMPLES, amended, dataset_url, mutation, upload


ARRAYS = {"Accept": ARRAY_MEDIA_TYPE}


@pytest.fixture
def client():
    return create_app(SAMPLES, {"TESTING": True}).test_client()


@pytest.mark.parametrize("pol", ["I", "V", "LHC", "RHC"])
def test_matrix_binary_native_equivalence(client, pol):
    manifest = client.get(dataset_url(client)).json
    with client.get(manifest["dynamic_url"], query_string={"pol": pol}, headers=ARRAYS) as response:
        header = decode(response)
    assert (header["dataset_id"], header["revision"], header["kind"]) == (
        manifest["dataset_id"], manifest["revision"], "dynamic",
    )
    binary = header["data"]
    assert binary["amplitude"].dtype == np.dtype("<f4")
    assert binary["amplitude"].shape == (2048, len(SAMPLES))
    native = [FitsSpectrum(str(path)) for path in SAMPLES]
    samples = [getattr(spectrum, SAMPLE_ARRAYS[pol]) for spectrum in native]
    np.testing.assert_array_equal(binary["velocity"], native[0].velocity_table)
    np.testing.assert_array_equal(binary["mjd"], [spectrum.mjd for spectrum in native])
    np.testing.assert_array_equal(binary["amplitude"], np.column_stack(samples))
    np.testing.assert_array_equal(binary["color_rms"], [spectral_rms(array) for array in samples])
    assert binary["observation_ids"] == [obs["id"] for obs in manifest["observations"]]
    assert binary["dimensions"] == ["velocity", "observation"] and binary["polarization"] == pol
    assert binary["velocity"].dtype == binary["mjd"].dtype == np.dtype("<f8")


def test_spectrum_and_light_binary_native_equivalence(client, tmp_path):
    manifest = client.get(dataset_url(client)).json
    cube = FitsCube(cat_with_source=tmp_path, fits_files=[], strict=True)
    cube.spectra = [FitsSpectrum(str(path), noise_estimator=POOLED_NOISE) for path in SAMPLES]
    observation = manifest["observations"][1]
    spectrum = read_science(client, observation["spectrum_url"], headers=ARRAYS)
    frame = cube.spectra[1].get_dataframe()
    np.testing.assert_array_equal(spectrum["velocity"], frame["Velocity"])
    assert spectrum["observation"]["id"] == observation["id"]
    for pol in SAMPLE_ARRAYS:
        np.testing.assert_array_equal(spectrum["amplitude"][pol], frame[pol])

    velocity = spectrum["velocity"][1245]
    with client.get(manifest["light_curve_url"], query_string={"velocity": velocity}, headers=ARRAYS) as response:
        header = decode(response)
    assert header["kind"] == "light"
    actual = header["data"]
    expected = cube.get_light_curve(velocity)
    np.testing.assert_array_equal(actual["mjd"], expected["MJD"])
    assert actual["channel"] == 1246 and actual["selected_velocity"] == velocity
    for pol in SAMPLE_ARRAYS:
        np.testing.assert_array_equal(actual["amplitude"][pol], expected[pol])
        np.testing.assert_array_equal(actual["rms"][pol], expected[f"{pol}_rms"])


@pytest.mark.parametrize(("cards", "code"), [
    ({"MOLECULE": "another transition"}, "transition_mismatch"),
    ({"FREQ": 6668520000.0}, "transition_mismatch"),
    ({"TUNIT1": "Jy"}, "unit_mismatch"),
    ({"SPECSYS": "BARYCENT"}, "velocity_frame_mismatch"),
    ({"VELREF": 1}, "velocity_frame_mismatch"),
    ({"HIERARCH GRIDMATCH": False}, "incompatible_grid"),
])
def test_native_operations_reject_incompatible_declarations(tmp_path, cards, code):
    client = create_app([SAMPLES[0], amended(tmp_path, **cards)], {"TESTING": True}).test_client()
    manifest = client.get(dataset_url(client)).json
    first, last = (item["id"] for item in manifest["observations"])
    for endpoint, query in (
        ("dynamic_url", {"layout": "native"}),
        ("light_curve_url", {"layout": "native", "velocity": 0}),
        ("velocity_average_url", {"velocity_min": -1, "velocity_max": 1}),
        ("integration_url", {"first": first, "last": last, "velocity_min": -1, "velocity_max": 1}),
    ):
        response = client.get(manifest[endpoint], query_string=query)
        assert response.status_code == 422 and response.json["error"]["code"] == code


def test_physical_boundaries_and_session_scoping():
    app = create_app([SAMPLES[0]], {"TESTING": True})
    client = app.test_client()
    manifest = client.get(dataset_url(client)).json
    axis = FitsSpectrum(str(SAMPLES[0])).velocity_table
    middle = axis[100] + (axis[101] - axis[100]) / 2
    low = axis[0] - (axis[1] - axis[0]) / 2
    high = axis[-1] + (axis[-1] - axis[-2]) / 2
    for velocity, channel in ((middle, 102), (low, 1), (high, len(axis)), (np.nextafter(high, np.inf), None)):
        query = {"layout": "native", "velocity": float(velocity)}
        data = read_science(client, manifest["light_curve_url"], query_string=query)
        if channel is None:
            assert np.isnan(data["native_channel"][0]) and np.isnan(data["amplitude"]["I"][0])
        else:
            assert data["native_channel"] == [channel]
            assert data["native_velocity"] == [axis[channel - 1]]
    obs = manifest["observations"][0]["id"]
    query = {"first": obs, "last": obs, "velocity_min": float(axis[100]),
             "velocity_max": float(np.nextafter(axis[101], -np.inf))}
    for upper in (query["velocity_max"], query["velocity_min"]):
        result = read_science(client, manifest["integration_url"], query_string={**query, "velocity_max": upper})
        assert result["channel_count"] == [1]
        assert result["velocity_start"] == result["velocity_end"] == [axis[100]]
        assert np.isnan(result["amplitude"]["I"][0]) and np.isnan(result["rms"]["I"][0])
    assert app.test_client().get(manifest["integration_url"], query_string=query).status_code == 404


def test_velocity_average_validates_bounds_and_keeps_unavailable_rows():
    app = create_app(SAMPLES, {"TESTING": True})
    client = app.test_client()
    manifest = client.get(dataset_url(client)).json
    target = manifest["velocity_average_url"]
    for query in ({"velocity_min": 0}, {"velocity_min": "nan", "velocity_max": 1},
                  {"velocity_min": 0, "velocity_max": "inf"}, {"velocity_min": 1, "velocity_max": 0}):
        response = client.get(target, query_string=query)
        assert response.status_code == 400 and response.json["error"]["code"] == "invalid_velocity_interval"
    bounds = {"velocity_min": 500, "velocity_max": 500}
    assert app.test_client().get(target, query_string=bounds).status_code == 404
    with client.get(target, query_string=bounds, headers=ARRAYS) as response:
        packet = decode(response)
    assert packet["kind"] == "velocity-average"
    data = packet["data"]
    assert data["observation_ids"] == [observation["id"] for observation in manifest["observations"]]
    assert data["velocity_bounds"] == [500, 500] and data["rms_scope"] == "per_observation"
    assert not data["channel_count"].any()
    assert np.isnan(data["velocity_start"]).all() and np.isnan(data["velocity_end"]).all()
    for pol in SAMPLE_ARRAYS:
        assert np.isnan(data["amplitude"][pol]).all() and np.isnan(data["rms"][pol]).all()
    options = {"format": "txt", "selection": [bounds]}
    with client.post(manifest["export_urls"]["physical-light"], json=options) as response:
        assert response.status_code == 200 and response.mimetype == "text/plain"
        text = response.get_data(as_text=True).splitlines()
    headings = next(line[2:].split("\t") for line in text if line.startswith("# observation_id\t"))
    rows = [dict(zip(headings, line.split("\t"), strict=True)) for line in text if not line.startswith("#")]
    assert [row["observation_id"] for row in rows] == data["observation_ids"]
    assert all(row["native_channel_count"] == "0" and row["I_rms"] == "nan" for row in rows)


def test_float64_fits_keeps_native_precision(tmp_path):
    path = tmp_path / "double.fits"
    delta = 2 ** -36
    with fits.open(SAMPLES[0]) as hdus:
        columns = []
        for column in hdus[1].columns:
            array = np.asarray(hdus[1].data[column.name], dtype=np.float64)
            array[1000] += delta
            columns.append(fits.Column(name=column.name, format="D", unit=column.unit, array=array))
        table = fits.BinTableHDU.from_columns(columns, header=hdus[1].header)
        fits.HDUList([hdus[0], table]).writeto(path)
    client = create_app([path], {"TESTING": True}).test_client()
    manifest = client.get(dataset_url(client)).json
    with client.get(manifest["dynamic_url"], query_string={"pol": "LHC"}, headers=ARRAYS) as response:
        matrix = decode(response)["data"]["amplitude"]
    assert matrix.dtype == np.dtype("<f8")
    assert matrix[1047, 0] != np.float32(matrix[1047, 0])
    with client.get(manifest["observations"][0]["spectrum_url"], headers=ARRAYS) as response:
        np.testing.assert_array_equal(matrix[:, 0], decode(response)["data"]["amplitude"]["LHC"])


def test_binary_reservation_admission_and_response_lifetime():
    app = create_app(SAMPLES * 64, {"TESTING": True, "SCIENCE_CONCURRENCY": 1})
    client, other = app.test_client(), app.test_client()
    with client.get(dataset_url(client)) as response:
        url = response.json["dynamic_url"]
    admission = app.extensions["resources"]
    admission.memory_budget = 10 * MiB
    with client.get(url) as response:
        assert response.status_code == 503
    admission.memory_budget = 20 * MiB
    assert other.get(url, headers=ARRAYS).status_code == 404
    with client.get(url, headers=ARRAYS, buffered=False) as response:
        assert response.status_code == 200
        assert next(iter(response.response)).startswith(b"RT4B")
        assert [ticket.operation for ticket in admission.active] == ["science"]
        assert client.get(url, headers=ARRAYS).status_code == 503
    assert not admission.active
    assert mutation(client, "/close_dataset").status_code == 303
    assert upload(client, SAMPLES[0]).status_code == 303
    assert client.get(url, headers=ARRAYS).status_code == 404


@pytest.mark.parametrize("explicit,first,second,native_error", [
    (False, 6668518000, 6668518070, None),
    (False, 6668518000, 6668519000, "transition_mismatch"),
    (False, 6668518070, 6668519000, "transition_mismatch"),
    (True, 6668518000, 6668518070, "transition_mismatch"),
    (True, 6668518000, 6668519000, "transition_mismatch"),
    (True, 6668518070, 6668519000, "transition_mismatch"),
])
def test_rest_compatibility_for_one_molecule(tmp_path, explicit, first, second, native_error):
    def observation(hz):
        hands = dict(FREQ1=hz, FREQ2=hz) if explicit else {}
        return amended(tmp_path, f"{hz}.fits", MOLECULE="CH3OH 6668", FREQ=hz, RESTFRQ=hz, **hands)

    check_layouts([observation(first), observation(second)], native_error,
                  "incompatible_grid" if native_error else None)


def check_layouts(paths, native_error, matrix_error):
    client = create_app(paths, {"TESTING": True}).test_client()
    manifest = client.get(dataset_url(client)).json
    for query, error in (({"layout": "native"}, native_error), ({}, matrix_error)):
        with client.get(manifest["dynamic_url"], query_string=query, headers=ARRAYS) as result:
            if error:
                assert result.status_code == 422 and result.json["error"]["code"] == error
            else:
                assert result.status_code == 200
    for item in manifest["observations"]:
        with client.get(item["spectrum_url"], headers=ARRAYS) as result:
            assert result.status_code == 200


def test_rest_properties_are_recorded_not_inferred(tmp_path):
    from rt4_simple_fits_viewer.datasets import original_properties

    old = original_properties(SAMPLES[0])
    assert old["Rest frequency handling"] == "Unknown"
    assert old["LHC Declared REST"] == "Unavailable" and "TRNID1" not in old
    path = amended(tmp_path, RESTPOL="native", TRNCONF=True, FREQ1=6668519000, FREQ2=6668518000,
                   TRNID1="ch3oh_6668", TRNID2="UNKNOWN", RDECL1=6668519000, RCORR1=0,
                   TRNMAT1="range", TUNDIFF2=4, TUNGRID2=False)
    fields = original_properties(path)
    assert fields["LHC Effective REST"] == "6668.519000 MHz"
    assert fields["RHC Effective REST"] == "6668.518000 MHz"
    assert fields["LHC Correction"] == "+0 Hz" and fields["RHC Correction"] == "Unavailable"
    assert fields["TRNID1"] == "ch3oh_6668" and fields["TRNMAT1"] == "range"
    assert "Conflicting" in fields["REST warnings"] and "RHC incompatible" in fields["REST warnings"]
    assert "RHC unidentified" in fields["REST warnings"] and "4" in fields["RHC tuning"]


@pytest.mark.parametrize("change,native_error", [
    ("channel_count", None),
    ("shift", None),
    ("hands", "incompatible_grid"),
    ("water", "transition_mismatch"),
])
def test_native_vs_matrix_grid_requirements(tmp_path, change, native_error):
    path = tmp_path / "second.fits"
    with fits.open(SAMPLES[0]) as hdus:
        table = hdus[1]
        if change == "channel_count":
            table.data = table.data[:1024].copy()
        elif change == "shift":
            table.header["DOPP_VTO"] += 1
        elif change == "hands":
            table.header.update(FREQ1=table.header["FREQ"], FREQ2=table.header["FREQ"] + 1000)
        else:
            table.header.update(MOLECULE="H2O 22235", FREQ=22235080000, RESTFRQ=22235080000)
        hdus.writeto(path)
    check_layouts([SAMPLES[0], path], native_error, native_error or "incompatible_grid")
