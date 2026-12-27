"""RT4-060. Compare mixed native analyses to individual, unchanged FITS products."""

from csv import DictReader
from io import StringIO
from itertools import permutations

from astropy.io import fits
import numpy as np
import pytest

from rt4_online import create_app
from rt4_online.api.analysis import averaged_spectrum, integrated_light_curve, physical_integration, velocity_average
from rt4_online.api.services import SAMPLE_ARRAYS, matrix_data, native_map_data, physical_light_curve, spectrum_data
from rt4_online.archive_live import refresh
from rt4_online.datasets import ViewerError, load_dataset
from rt4_online.flags import ArchiveFlags
from test_archive_live import tree
from test_archive_write import Session, operator
from test_transitions import M, X, X_KEY, X_CARDS, policy
from test_viewer import SAMPLES, amended, dataset_url, upload


HISTORICAL = 12178594730


@pytest.mark.parametrize("archive", [True, False])
def test_mixed_x_opens(tree, archive):
    root, index, band = tree
    folder = band.with_name("x_band")
    folder.mkdir()
    files = [
        amended(folder, "old.fits", MOLECULE=M, FREQ=HISTORICAL, RESTFRQ=HISTORICAL),
        amended(folder, "new.fits", **X_CARDS),
    ]
    if archive:
        refresh(root, index)
        dataset = Session(operator(tree), X_KEY).dataset
    else:
        dataset = load_dataset(files)
    result = native_map_data(dataset, "I")
    assert result["channel_counts"] == [2048, 2048]
    np.testing.assert_equal(result["velocity"], np.concatenate([s.velocity_table for s in dataset._spectra]))


def product(root, hz, **kwargs):
    return amended(root, f"{hz}.fits", FREQ=hz, RESTFRQ=hz, **kwargs)


@pytest.mark.parametrize("a,b", [(6668518000, HISTORICAL), (4592976000, 4593098000),
                                  (12162594999, 12162595000), (12194595000, 12194595001),
                                  (2178595000, 2178595000)])
def test_wrong_or_unknown_transition_even_with_identical_labels(tmp_path, a, b):
    data = load_dataset([product(tmp_path, a), amended(tmp_path, FREQ=b, RESTFRQ=b)])
    for operation in (native_map_data, matrix_data):
        with pytest.raises(ViewerError) as error:
            operation(data, "I")
        assert error.value.code == "transition_mismatch"
    assert spectrum_data(data, data.observation_ids[0])["observation"]["rest_frequency_hz"] == a


@pytest.mark.parametrize("bounds", [(12162595000, 12194595000), (4592926000, 4593026000),
                                    (6668518000, 6668518070), (HISTORICAL, 12178595000)])
def test_closed_windows_and_consistent_modern_hands(tmp_path, bounds):
    files = [product(tmp_path, hz, FREQ1=hz, FREQ2=hz) for hz in bounds]
    for order in (files, files[::-1]):
        data = load_dataset(order)
        assert native_map_data(data, "I")["channel_counts"] == [2048, 2048]
        for operation in (lambda: matrix_data(data, "I"), lambda: averaged_spectrum(data, 0, 2),
                          lambda: integrated_light_curve(data, 0, 2, 100, 200)):
            with pytest.raises(ViewerError) as error:
                operation()
            assert error.value.code == "incompatible_grid"


def test_local_policy_is_bound_to_revision(tmp_path, policy):
    rules, apply = policy
    rules[X]["frequency_range"][0] = HISTORICAL
    apply()
    files = [product(tmp_path, hz) for hz in (HISTORICAL, X_CARDS["FREQ"])]
    original = load_dataset(files)
    rules["overlap"] = dict(sub_cat="m_band", frequency_range=[HISTORICAL, HISTORICAL])
    apply()
    with pytest.raises(ViewerError, match="Ambiguous"):
        native_map_data(load_dataset(files))
    flags = ArchiveFlags.initial(original, {files[1].name})
    assert native_map_data(flags.active_dataset())["channel_counts"] == [2048]
    assert native_map_data(flags.edited([]).active_dataset())["channel_counts"] == [2048, 2048]
    del rules["overlap"]
    rules[X]["accepted_frequencies"] = [HISTORICAL]
    apply()
    with pytest.raises(ViewerError, match="discrete"):
        native_map_data(load_dataset(files))
    rules["wrong line"] = rules.pop(X)
    apply()
    with pytest.raises(ViewerError, match="SALSA"):
        native_map_data(load_dataset([files[0], files[0]]))
    explicit = product(tmp_path, 6668518070, FREQ1=6668518070, FREQ2=6668518070)
    with pytest.raises(ViewerError, match="legacy"):
        native_map_data(load_dataset([explicit, SAMPLES[0]]))


@pytest.mark.parametrize("hdu,cards", [(0, dict(RESTFRQ=12178595000)), (1, dict(RESTFREQ=12178595000)),
                                      (1, dict(FREQ1=HISTORICAL)),
                                      (1, dict(FREQ1=HISTORICAL, FREQ2=12178595000))])
def test_one_product_conflicts_are_never_excused_by_same_transition(tmp_path, hdu, cards):
    first = product(tmp_path, HISTORICAL)
    bad = tmp_path / "conflict.fits"
    with fits.open(first) as hdus:
        hdus[hdu].header.update(cards)
        hdus.writeto(bad)
    data = load_dataset([first, bad])
    for operation in (native_map_data, matrix_data):
        with pytest.raises(ViewerError, match="FREQ|polarizations"):
            operation(data, "I")


def test_per_epoch_selection_and_profile_results(tmp_path):
    files = []
    for i, (bw, n, hz, shift) in enumerate([(1, 1024, HISTORICAL, 0), (2, 2048, 12178595000, 0),
                                            (4, 2048, HISTORICAL, 0), (2, 2048, 12178595000, 150)]):
        path = tmp_path / f"{i}.fits"
        with fits.open(SAMPLES[0]) as hdus:
            table = hdus[1]
            table.data = table.data[:n].copy()
            table.header.update(FREQ=hz, RESTFRQ=hz, FRQ_RANG=bw, DOPP_VTO=shift)
            hdus.writeto(path)
        files.append(path)
    for order in (files, files[::-1]):
        data = load_dataset(order)
        assert len({s.mjd for s in data._spectra}) == 1
        assert len(set(data.observation_ids)) == 4
        light = physical_light_curve(data, -2.)
        missing = physical_light_curve(data, 1e4)
        assert np.isnan(missing["native_channel"]).all()
        assert len(set(light["native_channel"][np.isfinite(light["native_channel"])])) == 3
        mean = velocity_average(data, -20., 0.)
        flux = physical_integration(data, 0, 4, -20., 0., profile="I")
        assert sorted(flux["channel_count"])[0] == 0
        for i, path in enumerate(order):
            one = load_dataset([path])
            spectrum, = one._spectra
            axis = spectrum.velocity_table
            np.testing.assert_equal(data._spectra[i].velocity_table, axis)
            assert spectrum.input_axis.convention == "rt4-full-band-v2"
            k = int(np.argmin(abs(axis + 2.)))
            if axis[0] <= -2 <= axis[-1]:
                assert light["native_channel"][i] == k + 1 and light["native_velocity"][i] == axis[k]
            else:
                assert np.isnan(light["native_channel"][i])
            for combined, single in ((light, physical_light_curve(one, -2.)),
                                     (mean, velocity_average(one, -20., 0.)),
                                     (flux, physical_integration(one, 0, 1, -20., 0., profile="I"))):
                for key in ("channel_count", "native_channel", "native_velocity", "velocity_start", "velocity_end"):
                    if key in single:
                        np.testing.assert_equal(combined[key][i], single[key][0])
                for field in ("amplitude", "rms", "profile"):
                    for key, values in single.get(field, {}).items():
                        np.testing.assert_equal(combined[field][key][i], values[0])
            selected = (axis >= -20) & (axis <= 0)
            for pol, field in SAMPLE_ARRAYS.items():
                samples = getattr(spectrum, field)[selected].astype(float)
                expected = np.trapezoid(samples, x=axis[selected]) if len(samples) > 1 else np.nan
                np.testing.assert_allclose(flux["amplitude"][pol][i], expected, rtol=2e-6, atol=1e-7)


def test_upload_metadata_and_native_exports(tmp_path):
    files = [product(tmp_path, HISTORICAL, MOLECULE=M), amended(tmp_path, **X_CARDS)]
    client = create_app(config={"TESTING": True}).test_client()
    client.get("/")
    assert upload(client, *files).status_code == 303
    manifest = client.get(dataset_url(client)).json
    first, last = manifest["observations"]
    assert first["identified_transition"] == last["identified_transition"] == X
    span = dict(first=first["id"], last=last["id"], velocity_min=-6., velocity_max=0.)
    for entry in [dict(velocity=-3.), dict(source_type="velocity_integral", **span),
                  dict(source_type="velocity_centroid", polarization="I", **span)]:
        response = client.post(manifest["export_urls"]["physical-light"], json=dict(format="csv", selection=[entry]))
        rows = list(DictReader(StringIO(response.text)))
        assert [row["observation_id"] for row in rows] == [first["id"], last["id"]]
        assert [float(row["rest_frequency_hz"]) for row in rows] == [HISTORICAL, X_CARDS["FREQ"]]


@pytest.mark.parametrize("offset,step", [("frequency", 70), ("velocity", 7e-7)])
def test_shared_grid_rejects_extremes_even_with_middle_reference(tmp_path, offset, step):
    files = []
    for i in range(3):
        hz = HISTORICAL + (i * step if offset == "frequency" else 0)
        files.append(amended(tmp_path, f"{i}.fits", FREQ=hz, RESTFRQ=hz,
                             DOPP_VTO=i * step if offset == "velocity" else 0))
    for order in permutations(files):
        data = load_dataset(order)
        assert len(native_map_data(data, "I")["mjd"]) == 3
        with pytest.raises(ViewerError) as error:
            matrix_data(data, "I")
        assert error.value.code == "incompatible_grid"
