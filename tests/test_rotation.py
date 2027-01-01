"""Exact native permutations and end-to-end session/physical FITS contracts."""
from io import BytesIO
from random import Random
from zipfile import ZipFile

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.fits_spectrum import EDGE_CHANNELS
import numpy as np
import pytest

from rt4_online import create_app, rotation
from rt4_online.api.analysis import integrated_light_curve
from rt4_online.datasets import ViewerError, load_dataset
from test_viewer import SAMPLES, dataset_url, mutation, upload


@pytest.fixture
def app():
    return create_app(config={"TESTING": True})


def operate(client, url, action, first=0, last=None, **options):
    body = dict(action=action, **options)
    with client.session_transaction() as state:
        token = state["csrf"]
    if action == "undo":
        body["observation_id"] = client.get(url).json["observations"][first]["id"]
    elif action not in ("undo_all", "archive"):
        rows = client.get(url).json["observations"]
        body.update(first=rows[first]["id"], last=rows[first if last is None else last]["id"])
    return client.post(url + "/rotation", json=body, headers={"X-CSRF-Token": token})


def impulse(tmp_path, count=2048):
    path = tmp_path / f"pulse-{count}.fits"
    with fits.open(SAMPLES[0]) as hdus:
        table = fits.BinTableHDU.from_columns(hdus[1].columns, nrows=count, header=hdus[1].header)
        for pol in ("Pol 1", "Pol 2"):
            table.data[pol][:] = np.resize(hdus[1].data[pol], count)
        table.data["Pol 1"][-EDGE_CHANNELS - 1] = 1234.5
        table.data["Pol 1"][-EDGE_CHANNELS - 2] = 0.
        table.data["Pol 1"][0] = 100.
        fits.HDUList([hdus[0], table, fits.ImageHDU(np.arange(20))]).writeto(path)
    return path


@pytest.mark.parametrize("pol", ["both", "I", "V", "LHC", "RHC"])
@pytest.mark.parametrize("n", [2048, 4096])
def test_permutation(tmp_path, pol, n):
    data = load_dataset([impulse(tmp_path, n)])
    key, = data.observation_ids
    original = data.spectrum(key)
    rng = Random(106)
    total = 0
    steps = [0, n, 1, -1, 10, -5, 20, -25, 10, 20, 30, -60, 8195, -8195]
    steps.extend(rng.randint(-50000, 50000) for _ in range(80))
    steps.append(-sum(steps))
    for k in steps:
        data, _ = rotation.edit(data, dict(action="rotate", first=key, last=key, channels=k, pol=pol))
        total = (total + k) % n
        row = data.spectrum(key)
        assert np.array_equal(row.velocity_table, original.velocity_table)
        source = (np.arange(n) + total) % n
        expected = {p: getattr(original, f)[source] if pol in ("both", p) else getattr(original, f)
                    for p, f in rotation.FIELDS.items()}
        if pol in ("LHC", "RHC"):
            expected["I"] = (expected["LHC"] + expected["RHC"]) / 2
            expected["V"] = (expected["RHC"] - expected["LHC"]) / 2
        for p, field in rotation.FIELDS.items():
            assert np.array_equal(getattr(row, field), expected[p])
        if total == 1 and pol in ("both", "LHC"):
            assert row.lhc_tab[EDGE_CHANNELS - 1] == 1234.5
            assert not rotation.deterministic(row, "LHC", np.array([EDGE_CHANNELS]))[0]
    for field in rotation.FIELDS.values():
        assert np.array_equal(getattr(row, field), getattr(original, field))


def test_writes(app, tmp_path, monkeypatch):
    path = impulse(tmp_path)
    raw = path.read_bytes()
    client = app.test_client()
    upload(client, path)
    initial = dataset_url(client)
    result = operate(client, initial, "rotate", channels=1, pol="both")
    assert result.status_code == 200, result.text
    url = result.json["dataset_url"]
    assert client.get(initial).status_code == 404
    assert client.post(url + "/rotation", json={"action": "undo"}).status_code == 403
    with client.session_transaction() as state:
        owner = state["workspace"]

    def current():
        return app.extensions["workspaces"].current(owner, None).dataset

    row, = current()._spectra
    assert row.lhc_tab[23] == 1234.5
    assert operate(client, url, "save").status_code == 400
    with monkeypatch.context() as patch:
        patch.setattr(rotation, "original_bytes", lambda row: b"bad FITS")
        assert operate(client, url, "save", confirm=True).status_code == 422
    assert dataset_url(client) == url and current()._spectra[0] is row
    copy = operate(client, url, "export")
    assert copy.status_code == 200, copy.text
    assert current()._spectra[0].lhc_tab[23] == 1234.5 and dataset_url(client) == url
    with fits.open(path) as old, fits.open(BytesIO(copy.data)) as new:
        for column, field in (("Pol 1", "lhc_tab"), ("Pol 2", "rhc_tab")):
            expected = old[1].data[column].copy()
            interior = slice(EDGE_CHANNELS, -EDGE_CHANNELS)
            expected[interior] = getattr(row, field)[::-1][interior]
            assert np.array_equal(new[1].data[column], expected)
        assert old[1].header == new[1].header
        assert np.array_equal(old[2].data, new[2].data)
    product = tmp_path / "verified.fits"
    product.write_bytes(copy.data)
    decoded = FitsSpectrum(str(product))
    saved = operate(client, url, "save", confirm=True)
    assert saved.status_code == 200, saved.text
    assert not saved.json["rotation"]["undo"]
    url = saved.json["dataset_url"]
    for field in rotation.FIELDS.values():
        assert np.array_equal(getattr(decoded, field), getattr(current()._spectra[0], field))
    assert current()._spectra[0].lhc_tab[23] == 0
    assert operate(client, url, "save", confirm=True).status_code == 422
    assert operate(client, url, "export").data == copy.data and path.read_bytes() == raw


def test_stokes_session_and_range(app, tmp_path):
    a, b = app.test_client(), app.test_client()
    paths = [impulse(tmp_path, n) for n in (2048, 4096)]
    for client in (a, b):
        upload(client, *paths)
    before = dataset_url(b)
    url = dataset_url(a)
    assert b.get(url).status_code == 404
    assert operate(a, url, "archive").status_code == 403
    assert operate(a, url, "rotate", channels=True, pol="I").status_code == 400
    assert operate(a, url, "rotate", 1, 0, channels=1, pol="I").status_code == 400
    url = operate(a, url, "rotate", channels=-1, pol="I").json["dataset_url"]
    url = operate(a, url, "rotate", 0, 1, channels=4097, pol="LHC").json["dataset_url"]
    assert a.get(url).json["rotation"]["independent"] == [0]
    assert operate(a, url, "export", 0, 1).status_code == 422
    assert operate(a, url, "save", 0, 1, confirm=True).status_code == 422
    url = operate(a, url, "recalculate").json["dataset_url"]
    with ZipFile(BytesIO(operate(a, url, "export", 0, 1).data)) as products:
        assert len(products.namelist()) == 2
        for name, path in zip(products.namelist(), paths, strict=True):
            with fits.open(BytesIO(products.read(name))) as new, fits.open(path) as old:
                assert new[1].data["Pol 1"][24] == 0  # originally masked padding moved inward
                assert np.array_equal(new[1].data["Pol 1"][25:-24], old[1].data["Pol 1"][24:-25])
    url = operate(a, url, "undo").json["dataset_url"]
    # Recalculation discarded the independent edit. Undo now targets the hand.
    assert not a.get(url).json["rotation"]["independent"]
    assert a.get(url).json["rotation"]["dirty"] == [1]
    url = operate(a, url, "undo_all", confirm=True).json["dataset_url"]
    assert not a.get(url).json["rotation"]["dirty"]
    assert dataset_url(b) == before and not b.get(before).json["rotation"]["dirty"]


def test_noise_and_missing_samples(tmp_path):
    path = impulse(tmp_path)
    data = load_dataset([path, SAMPLES[1]])
    key = data.observation_ids[0]
    before = data.spectrum(key)
    args = dict(action="rotate", first=key, last=key, channels=113, pol="both")
    changed, _ = rotation.edit(data, args)
    assert changed._spectra[1] is data._spectra[1]
    result = integrated_light_curve(changed, 0, 1, 1, 200)
    row = changed.spectrum(key)
    assert row.rmsLhc != before.rmsLhc
    for p, field in rotation.FIELDS.items():
        expected = np.trapezoid(getattr(row, field)[:200].astype(float), row.velocity_table[:200])
        assert result["amplitude"][p][0] == pytest.approx(expected, rel=1e-13)
    with fits.open(path, mode="update") as hdus:
        hdus[1].data["Pol 1"][1000] = np.nan
    with pytest.raises(ViewerError):
        load_dataset([path, SAMPLES[1]])  # SALSA rejects this physical FITS null at admission.
    missing = load_dataset(SAMPLES[:2])
    sample = missing._spectra[-1]
    sample.lhc_tab = sample.lhc_tab.copy()
    sample.lhc_tab[1000] = np.nan
    args.update(first=missing.observation_ids[0], last=missing.observation_ids[-1])
    with pytest.raises(ViewerError, match="finite"):
        rotation.edit(missing, args)
    assert not missing.rotation_history


def test_conflicting_writers(app, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client = app.test_client()
    upload(client, SAMPLES[0])
    url = dataset_url(client)
    other = app.test_client()
    cookie = client.get_cookie("session")
    other.set_cookie("session", cookie.value)
    barrier = Barrier(2)
    original = rotation.edit

    def simultaneous(data, body):
        result = original(data, body)
        barrier.wait(timeout=10)
        return result

    monkeypatch.setattr(rotation, "edit", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(operate, browser, url, "rotate", pol="both", channels=1) for browser in (client, other)]
    assert sorted(f.result().status_code for f in futures) == [200, 409]
    with client.session_transaction() as state:
        current = app.extensions["workspaces"].current(state["workspace"], None)
    assert len(current.dataset.rotation_history) == 1
    assert rotation.shifts(current.dataset._spectra[0]).left == 1


def test_profile_cache_and_mask_after_undo():
    from rt4_online.api.analysis import physical_integration
    from rt4_online.api.services import native_map_data

    data = load_dataset(SAMPLES[:1])
    key, = data.observation_ids
    axis = data.spectrum(key).velocity_table

    def measure(dataset):
        return physical_integration(dataset, 0, 1, axis[0], axis[-1], profile="LHC", audit=True)

    original = measure(data)
    edited, _ = rotation.edit(data, dict(action="rotate", first=key, last=key, pol="LHC", channels=7))
    updated = measure(edited)
    assert updated["profile"]["peak_velocity"][0] != original["profile"]["peak_velocity"][0]
    assert updated["profile"]["velocity_centroid"][0] != original["profile"]["velocity_centroid"][0]
    assert native_map_data(edited)["color_rms"]["LHC"][0] == edited.spectrum(key).rmsLhc
    restored, _ = rotation.edit(edited, dict(action="undo", observation_id=key))
    again = measure(restored)
    for group in ("profile", "amplitude", "rms", "independent", "hanning"):
        for field in original[group]:
            np.testing.assert_array_equal(original[group][field], again[group][field])


def test_reversed_native_axis(tmp_path):
    data = load_dataset([impulse(tmp_path)])
    key, = data.observation_ids
    row = data.spectrum(key)
    row.velocity_table = row.velocity_table[::-1]
    result, _ = rotation.edit(data, dict(action="rotate", first=key, last=key, pol="both", channels=1))
    assert result.spectrum(key).lhc_tab[23] == 1234.5
    np.testing.assert_array_equal(result.spectrum(key).velocity_table, row.velocity_table)


def test_returned_impulse_and_frozen_pair(tmp_path):
    data = load_dataset([impulse(tmp_path)])
    key, = data.observation_ids
    original = data.spectrum(key)

    def turn(dataset, pol, k):
        return rotation.edit(dataset, dict(action="rotate", first=key, last=key, channels=k, pol=pol))[0]

    returned = turn(turn(data, "both", 1), "both", -1)
    product = rotation.product(returned.spectrum(key))
    assert product.lhc_tab[EDGE_CHANNELS] == 1234.5
    for field in rotation.FIELDS.values():
        np.testing.assert_array_equal(getattr(product, field), getattr(original, field))
    independent = turn(data, "V", 5)
    moved = turn(independent, "RHC", -9).spectrum(key)
    np.testing.assert_array_equal(moved.i_tab, original.i_tab)
    np.testing.assert_array_equal(moved.v_tab, original.v_tab[(np.arange(2048) + 5) % 2048])
    assert not np.array_equal(moved.rhc_tab, original.rhc_tab)
    with pytest.raises(ViewerError, match="Recalculate"):
        rotation.product(moved)


def test_interleaved_native_histories(tmp_path):
    paths = [impulse(tmp_path, n) for n in (2048, 4096)]
    base = load_dataset([*paths, paths[0]])
    a, b, c = base.observation_ids
    assert len({row.mjd for row in base._spectra}) == 1
    data = base

    def turn(key, k, pol="both", last=None):
        nonlocal data
        data, _ = rotation.edit(data, dict(action="rotate", channels=k, first=key, last=last or key, pol=pol))

    def undo(key):
        nonlocal data
        data, changed = rotation.edit(data, dict(action="undo", observation_id=key))
        assert changed == (key,)

    def verify(key, k):
        for field in rotation.FIELDS.values():
            values = getattr(base.spectrum(key), field)
            expected = values[(np.arange(values.size) + k) % values.size]
            np.testing.assert_array_equal(getattr(data.spectrum(key), field), expected)

    turn(a, 5)
    turn(b, 3)
    turn(a, -2)
    turn(c, -8195)
    undo(b)
    verify(b, 0)
    verify(a, 3)
    undo(a)
    verify(a, 5)
    undo(a)
    verify(a, 0)
    verify(c, -8195)
    undo(c)
    turn(a, 5, last=c)
    undo(b)
    for key in (a, c):
        verify(key, 5)
    verify(b, 0)
    snapshots = []
    for pol, k in [("V", -4097), ("I", 9), ("LHC", 12), ("both", -4), ("RHC", -7)]:
        snapshots.append(data.spectrum(a))
        turn(a, k, pol)
    for row in reversed(snapshots):
        undo(a)
        assert rotation.shifts(data.spectrum(a)) == rotation.shifts(row)
        for field in rotation.FIELDS.values():
            np.testing.assert_array_equal(getattr(data.spectrum(a), field), getattr(row, field))
    data, changed = rotation.edit(data, dict(action="undo_all"))
    assert set(changed) == {a, c} and not data.rotation_history
    assert data._spectra == base._spectra


def test_save_boundary_and_filtered_undo(app, monkeypatch):
    client = app.test_client()
    upload(client, *SAMPLES[:3])
    url = dataset_url(client)
    ids = [row["id"] for row in client.get(url).json["observations"]]
    with client.session_transaction() as state:
        owner = state["workspace"]

    def current():
        return app.extensions["workspaces"].current(owner, None).dataset

    original = current()
    url = operate(client, url, "rotate", 1, 2, channels=5, pol="both").json["dataset_url"]
    working = current()
    assert operate(client, url, "undo_all").status_code == 400
    assert operate(client, url, "save", 1, 2, confirm=False).status_code == 400
    assert operate(client, url, "export", 1, 2).status_code == 200
    assert operate(client, url, "export", 1).status_code == 200
    product = rotation.product

    def fail_second(row):
        if row is working._spectra[2]:
            raise OSError("second product failed")
        return product(row)

    with monkeypatch.context() as patch:
        patch.setattr(rotation, "product", fail_second)
        assert operate(client, url, "save", 1, 2, confirm=True).status_code == 422
    assert current() is working and len(current().rotation_history) == 2
    url = operate(client, url, "save", 1, confirm=True).json["dataset_url"]
    saved = current().spectrum(ids[1])
    assert not saved.lhc_tab[23] and saved.lhc_tab[24] == original.spectrum(ids[1]).lhc_tab[29]
    assert operate(client, url, "undo", 1).status_code == 422
    url = operate(client, url, "rotate", 1, channels=3, pol="both").json["dataset_url"]
    url = operate(client, url, "undo", 1).json["dataset_url"]
    assert current().spectrum(ids[1]) is saved
    assert set(current().rotation_history) == {ids[2]}
    url = mutation(client, url + "/session-flags", selected=ids[0]).json["dataset_url"]
    assert current().observation_ids == tuple(ids[1:])
    assert client.get(url).json["rotation"]["undo"] == {"1": [5, "both"]}
    url = operate(client, url, "undo_all", confirm=True).json["dataset_url"]
    assert current().observation_ids == tuple(ids[1:])
    assert current()._spectra == (saved, original.spectrum(ids[2]))
    assert not current().rotation_history
    assert operate(client, url, "archive").status_code == 403


def test_explicit_target_and_no_global_fallback(app):
    client = app.test_client()
    upload(client, *SAMPLES[:2])
    url = operate(client, dataset_url(client), "rotate", 1, channels=-7, pol="V").json["dataset_url"]
    with client.session_transaction() as state:
        headers = {"X-CSRF-Token": state["csrf"]}
    assert client.post(url + "/rotation", json={"action": "undo"}, headers=headers).status_code == 400
    assert operate(client, url, "undo", 0).json["error"]["code"] == "no_undo"
    assert operate(client, url, "restore").status_code == 400
    assert dataset_url(client) == url
    assert client.get(url).json["rotation"]["undo"] == {"1": [-7, "V"]}
    new_url = operate(client, url, "undo", 1).json["dataset_url"]
    assert client.get(url).status_code == 404
    assert not client.get(new_url).json["rotation"]["undo"]
