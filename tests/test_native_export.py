"""RT4-066. Exercise the streamed file, including its non-contributing epochs."""

from csv import DictReader
from io import BytesIO, StringIO
import json
from zipfile import ZipFile

from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.noise import CLIPPED_NOISE
import numpy as np
import pytest

from rt4_online import create_app
from rt4_online.api import native_export
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.datasets import load_dataset
from browser_native_grids import fixtures
from test_archive_live import tree
from test_archive_write import Session, operator
from test_viewer import SAMPLES, amended, dataset_url, upload


def unpack(response):
    assert response.status_code == 200 and response.mimetype == "application/zip"
    with response, ZipFile(BytesIO(response.data)) as archive:
        def records(name):
            return list(DictReader(StringIO(archive.read(name).decode())))
        return json.loads(archive.read("selection.json")), records("observations.csv"), records("samples.csv")


def test_native_round_trip(tmp_path):
    paths = fixtures(tmp_path)
    app = create_app(config={"TESTING": True})
    client = app.test_client()
    upload(client, *paths)
    url = dataset_url(client)
    with client.get(url) as result:
        original = result.json
    info, obs, samples = unpack(client.get(url + "/native-table?mode=full"))
    assert not app.extensions["resources"].active
    assert info["revision"] == original["revision"] and info["noise_estimator"] == CLIPPED_NOISE
    assert obs[0]["MJD"] == obs[1]["MJD"] and obs[0]["observation_id"] != obs[1]["observation_id"]
    assert [o["observation_id"] for o in obs] == [o["id"] for o in original["observations"]]
    assert len(samples) == 3963
    for i, (path, entry) in enumerate(zip(paths, obs, strict=True), 1):
        spectrum = FitsSpectrum(str(path), noise_estimator=CLIPPED_NOISE)
        width = len(spectrum.velocity_table)
        assert json.loads(entry["noise_windows"]) == [[25, 300], [width - 300, width - 25]]
        rows = [r for r in samples if r["observation_id"] == entry["observation_id"]]
        assert len(rows) == width
        for j, row in enumerate(rows):
            assert int(row["nr"]) == i and int(row["channel"]) == j + 1
            assert float(row["V_lsr (km/s)"]) == spectrum.velocity_table[j]
            assert float(row["rest_frequency_hz"]) == spectrum._rest_frequency_hz
            assert float(row["MJD"]) == spectrum.mjd and row["time_in_isoformat"] == spectrum.isotime
            assert row["unit"] == "Jy" and row["coverage"] == "full_native"
            assert int(row["edge_zeroed"]) == (j < 24 or j >= width - 24)
            for (pol, field), estimate in zip(SAMPLE_ARRAYS.items(), spectrum.noise_diagnostics, strict=True):
                assert float(row[pol]) == float(getattr(spectrum, field)[j])
                assert float(row[pol + "_error"]) == estimate.noise_std

    ids = [o["observation_id"] for o in obs]
    axis = FitsSpectrum(str(paths[0])).velocity_table
    query = dict(mode="range", first=ids[0], last=ids[3], velocity_min=axis[399], velocity_max=axis[401])
    info, summary, rows = unpack(client.get(url + "/native-table", query_string=query))
    assert [int(r["count"]) for r in summary] == [3, 3, 0, 2]
    assert summary[2]["coverage"] == "unavailable"
    assert [int(r["channel"]) for r in rows[:3]] == [400, 401, 402]
    query.update(first=ids[1], velocity_min=-1000, velocity_max=axis[400])
    _, summary, rows = unpack(client.get(url + "/native-table", query_string=query))
    assert summary[0]["coverage"] == "partial" and rows[0]["nr"] == "2"
    query.update(velocity_min=1000, velocity_max=1000)
    _, summary, rows = unpack(client.get(url + "/native-table", query_string=query))
    assert not rows and all(r["coverage"] == "unavailable" for r in summary)


def test_mixed_rest_and_single_center(tmp_path):
    rests = (12178594730, 12178595000)
    paths = [amended(tmp_path, f"{hz}.fits", FREQ=hz, RESTFRQ=hz, FRQ_RANG=width)
             for hz, width in zip(rests, [2, 4])]
    client = create_app(paths, {"TESTING": True}).test_client()
    url = dataset_url(client) + "/native-table"
    _, summary, rows = unpack(client.get(url + "?mode=full"))
    assert [float(o["rest_frequency_hz"]) for o in summary] == list(rests)
    for i, path in enumerate(paths):
        s = FitsSpectrum(str(path))
        section = rows[i * 2048:(i + 1) * 2048]
        assert all(float(r["rest_frequency_hz"]) == rests[i] for r in section)
        assert [float(r["V_lsr (km/s)"]) for r in section] == list(s.velocity_table)
    ref = section[1024]["V_lsr (km/s)"]
    oid = summary[-1]["observation_id"]
    _, _, single = unpack(client.get(url, query_string=dict(
        mode="range", first=oid, last=oid, velocity_min=ref, velocity_max=ref)))
    assert single == [section[1024] | {"coverage": "covered"}]


def test_native_descending_and_invalid_samples():
    dataset = load_dataset(SAMPLES[:1])
    s = dataset._spectra[0]
    s.velocity_table = s.velocity_table[::-1]
    s.i_tab = s.i_tab.copy()
    s.i_tab[31] = np.nan
    requested = s.velocity_table[31]
    header, row = native_export.samples(dataset, 0, 1, (requested, requested))
    record = dict(zip(header, row, strict=True))
    assert record["channel"] == 32 and record["I"] == "nan" and record["edge_zeroed"] == 0
    assert record["LHC"] == s.lhc_tab[31]
    assert record["unit"] != "Jy"


def test_native_archive_snapshot_and_stale_selection(tree):
    session = Session(operator(tree))
    url = session.url + "/native-table?mode=full"
    pending = session.client.get(url, buffered=False)
    session.edit()
    _, original, _ = unpack(pending)
    assert [o["filename"] for o in original] == ["b.fits"]
    assert session.client.get(url).status_code == 404
    _, restored, _ = unpack(session.client.get(session.url + "/native-table?mode=full"))
    assert [o["archived_flag"] for o in restored] == ["1", "0"]


def test_native_guards_cleanup_and_cancellation(monkeypatch):
    app = create_app(SAMPLES, {"TESTING": True})
    admission = app.extensions["resources"]
    client = app.test_client()
    base = dataset_url(client)
    url = base + "/native-table"
    with client.get(base) as result:
        ids = [o["id"] for o in result.json["observations"]]
    assert app.test_client().get(url + "?mode=full").status_code == 404
    assert client.get(url.replace(base.split("/")[-1], "stale") + "?mode=full").status_code == 404
    query = dict(mode="range", first=ids[0], last=ids[-1], velocity_min=-10, velocity_max=5)
    for change in (dict(first="stale"), dict(velocity_min="nan"), dict(velocity_max="inf"),
                   dict(first=ids[-1], last=ids[0]), dict(velocity_min=10), dict(mode="full"),
                   dict(path="/tmp"), dict(first=ids[:2])):
        assert client.get(url, query_string=query | change).status_code in (400, 404)
    with client.head(url, query_string=query) as head:
        assert head.status_code == 200
    assert not admission.active
    with client.get(url, query_string=query, buffered=False) as response:
        assert next(response.response).startswith(b"PK")
        assert admission.active
    assert not admission.active

    def broken(*args):
        raise RuntimeError("interrupted")
    monkeypatch.setattr(native_export, "samples", broken)
    with client.get(url, query_string=query, buffered=False) as response:
        with pytest.raises(RuntimeError, match="interrupted"):
            response.get_data()
    assert not admission.active
    admission.memory_budget = 256 * 1024
    assert client.get(url, query_string=query).status_code == 503
    assert not admission.active
