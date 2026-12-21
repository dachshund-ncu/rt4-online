"""PI-approved historical compatibility, counted by observation rather than hand."""

from csv import DictReader
from io import StringIO

from ncu_salsa_rt4 import FitsSpectrum
import numpy as np
import pytest

from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from science_response import read_science
from test_analysis import bounds, manifest
from test_periodicity import session_headers, snapshot
from test_viewer import SAMPLES, amended, dataset_url, mutation, upload


@pytest.mark.parametrize("cards,unit,status,lhc,rhc", [
    ({}, None, None, "undeclared", "undeclared"),
    (dict(TUNIT1="", TUNIT2="   ", BUNIT=""), None, None, "undeclared", "undeclared"),
    (dict(TUNIT1="Jy"), None, "incomplete", "Jy from TUNIT1", "undeclared"),
    (dict(TUNIT2="K"), None, "incomplete", "undeclared", "K from TUNIT2"),
    (dict(BUNIT="Jy"), "Jy", None, "Jy from BUNIT", "Jy from BUNIT"),
    (dict(TUNIT1="K", BUNIT="K"), "K", None, "K from TUNIT1", "K from BUNIT"),
    (dict(TUNIT2="", BUNIT="mJy"), "mJy", None, "mJy from BUNIT", "mJy from BUNIT"),
    (dict(TUNIT1=7, BUNIT="K"), None, "malformed", "K from BUNIT", "K from BUNIT"),
    (dict(BUNIT=42), None, "malformed", "undeclared", "undeclared"),
    (dict(TUNIT1="K", TUNIT2="Jy"), None, "conflicting", "K from TUNIT1", "Jy from TUNIT2"),
    (dict(TUNIT1="Jy", TUNIT2="Jy", BUNIT="K"), None, "conflicting",
     "Jy from TUNIT1 (conflicts with BUNIT)", "Jy from TUNIT2 (conflicts with BUNIT)"),
])
def test_properties_and_standalone_admission(tmp_path, cards, unit, status, lhc, rhc):
    path = amended(tmp_path, **cards)
    client = create_app([path], {"TESTING": True}).test_client()
    data = manifest(client)
    single = read_science(client, data["observations"][0]["spectrum_url"])
    diag = FitsSpectrum(str(path)).unit_diagnostics
    assert single["amplitude_unit"]["declared"] == list(diag.declared)
    assert single["amplitude_unit"]["unit"] == unit and single["amplitude_unit"].get("status") == status
    fields = single["metadata"]
    assert fields["LHC amplitude unit"] == lhc and fields["RHC amplitude unit"] == rhc
    for key in ("TUNIT1", "TUNIT2", "BUNIT"):
        value = fields["HDU 1 " + key]
        if key not in cards:
            assert value == "missing"
        elif not isinstance(cards[key], str):
            assert value == f"malformed ({cards[key]})"
        elif not cards[key].strip():
            assert value.startswith("empty")
        else:
            assert value == cards[key]
    if diag.conflicting:
        error = client.get(data["dynamic_url"]).json["error"]
        assert error["code"] == "unit_mismatch" and "Jy" in error["message"] and "K" in error["message"]
        if diag.conflicting_fallback_count:
            assert "BUNIT" in error["message"]
    else:
        matrix = read_science(client, data["dynamic_url"])
        assert matrix["amplitude_unit"] == single["amplitude_unit"]
        assert bool(matrix["warnings"]) == (unit is None)
        if diag.malformed_count:
            assert "Malformed" in matrix["warnings"][0]


@pytest.mark.parametrize("unit", ["Jy", "K", "mJy"])
@pytest.mark.parametrize("declared_first", [True, False])
def test_incomplete_coverage_calculations_and_exports(tmp_path, unit, declared_first):
    known = amended(tmp_path, BUNIT=unit)
    paths = [known, SAMPLES[0]] if declared_first else [SAMPLES[0], known]
    client = create_app(config={"TESTING": True}).test_client()
    assert upload(client, *paths).status_code == 303
    data = manifest(client)
    rows = data["observations"]
    assert data["unit_distribution"] == f"{unit} (1), undeclared (1)"
    assert [r["filename"] for r in rows] == [p.name for p in paths]
    ids = [r["id"] for r in rows]
    selected = bounds(data, 0, 1)
    spectra = [FitsSpectrum(str(p)) for p in paths]
    axis = spectra[0].velocity_table
    v = float(axis[1000])
    interval = dict(velocity_min=float(axis[1000]), velocity_max=float(axis[1010]))
    for endpoint, query in [
        ("dynamic_url", {}), ("dynamic_url", dict(layout="native")),
        ("light_curve_url", dict(velocity=v)), ("light_curve_url", dict(velocity=v, layout="native")),
        ("average_url", selected), ("velocity_average_url", interval),
        ("integration_url", dict(selected, lower=999, upper=1012)),
        ("integration_url", dict(selected, **interval)), ("diagnostics_url", selected),
    ]:
        result = read_science(client, data[endpoint], query_string=query)
        assert result["observation_ids"] == ids
        assert result["amplitude_unit"] == {"unit": None, "declared": [unit], "status": "incomplete"}
        assert result.get("integrated_unit") is None
        warning = result["warnings"][0]
        assert f"{unit} (1)" in warning and "undeclared (1)" in warning and "No unit conversion" in warning
        if endpoint == "dynamic_url" and query:
            np.testing.assert_array_equal(result["velocity"], np.concatenate([s.velocity_table for s in spectra]))
            np.testing.assert_array_equal(result["amplitude"], np.concatenate([s.i_tab for s in spectra]))
        if endpoint == "average_url":
            for pol, field in SAMPLE_ARRAYS.items():
                np.testing.assert_array_equal(result["amplitude"][pol], getattr(spectra[0], field))
    index = paths.index(known)
    one = read_science(client, data["average_url"], query_string=bounds(data, index, index))
    assert one["amplitude_unit"]["unit"] == unit and not one["warnings"]
    source = snapshot(data, [1., 2.], [1., 1.])
    headers = session_headers(client)
    assert client.post(data["periodicity_url"], json=source, headers=headers).status_code == 200
    assert client.post(data["periodicity_url"], json=dict(source, unit=unit), headers=headers).status_code == 400
    for kind, selection, column in (
        ("physical-light", dict(velocity=v), "value_unit"),
        ("physical-light", interval, "value_unit"),
        ("physical-integrated", dict(selected, **interval), "value_unit"),
        ("rms", selected, "FITS_amplitude_unit"),
    ):
        with client.post(data["export_urls"][kind], json=dict(selection=[selection], format="csv")) as response:
            assert response.status_code == 200
            records = list(DictReader(StringIO(response.text)))
        labels = [unit if path == known else "undeclared" for path in paths]
        if kind == "physical-integrated":
            labels = [unit + " km/s" if path == known else "undeclared_amplitude_unit*km/s" for path in paths]
        assert [r[column] for r in records] == labels
        if kind == "physical-light" and "velocity" in selection:
            for row, s in zip(records, spectra, strict=True):
                for pol, field in SAMPLE_ARRAYS.items():
                    assert float(row[pol]) == getattr(s, field)[1000]


@pytest.mark.parametrize("unit", ["Jy", "K"])
def test_consistent_declarations_and_fallback(tmp_path, unit):
    paths = [amended(tmp_path, TUNIT1=unit, TUNIT2=unit), amended(tmp_path, name="fallback.fits", BUNIT=unit)]
    client = create_app(paths, {"TESTING": True}).test_client()
    data = manifest(client)
    assert data["unit_distribution"] == f"{unit} (2)"
    result = read_science(client, data["dynamic_url"])
    assert result["amplitude_unit"]["unit"] == unit and not result["warnings"]


def test_conflicting_observations_can_be_selected_locally(tmp_path):
    paths = [amended(tmp_path, BUNIT="Jy"), amended(tmp_path, name="k.fits", BUNIT="K"), SAMPLES[0]]
    client = create_app(paths, {"TESTING": True}).test_client()
    url = dataset_url(client)
    data = client.get(url).json
    error = client.get(data["dynamic_url"], query_string={"layout": "native"}).json["error"]
    assert error["code"] == "unit_mismatch"
    assert all(text in error["message"] for text in ("Jy (1)", "K (1)", "undeclared (1)", "Flags"))
    flags = client.get(url + "/session-flags").json["observations"]
    assert [r["unit_label"] for r in flags] == ["Jy", "K", "undeclared"]
    assert mutation(client, url + "/session-flags", excluded=flags[1]["id"]).status_code == 200
    result = read_science(client, manifest(client)["dynamic_url"])
    assert result["observation_ids"] == [flags[0]["id"], flags[2]["id"]]
    assert result["amplitude_unit"]["status"] == "incomplete"
