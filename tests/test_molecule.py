"""RT4-056. Only disposable FITS trees, including all write and recovery tests."""

import csv
import json
from types import SimpleNamespace

from astropy.io import fits
import numpy as np
from ncu_salsa_rt4 import FitsSpectrum
import pytest

from rt4_online import archive_live, archive_replacement, molecule, molecule_write, pilot
from rt4_online.archive_pilot import _TUNING_LAYOUT
from rt4_online.transitions import load_registry, validate

from test_viewer import SAMPLES, amended


M = "CH3OH 6668"
FREQ = 6668518000


def classify(*extra, label=M, hz=FREQ, registry=None, band="m_band"):
    cards = [[1, "MOLECULE", label, ""]] if label is not None else []
    if hz is not None:
        cards.append([1, "FREQ", hz, "Hz"])
    return molecule.diagnose(cards + list(extra), registry or load_registry(), band)


@pytest.mark.parametrize("line", molecule.REFERENCE.transitions, ids=lambda line: line.id)
def test_all_closed_windows(line):
    registry = load_registry()
    rule = registry.lines[line.fits_label]
    for hz in (*rule.frequency_range, line.rest_frequency_hz):
        result = classify(label=line.fits_label, hz=hz, registry=registry, band=rule.sub_cat)
        assert result["status"] == "MATCH" and result["transition_id"] == line.id and not result["block"]


@pytest.mark.parametrize(
    "label,status",
    [
        ("ch3oh_6668", "COSMETIC"),
        ("Other", "MISMATCH"),
        ("", "MISSING"),
        (None, "MISSING"),
        ("H2O", "OTHER_TRANSITION"),
        ("CH3OH 12178", "OTHER_TRANSITION"),
    ],
)
def test_labels(label, status):
    assert classify(label=label)["status"] == status
    assert classify(label="exOH 6030", hz=6030747000, band="exoh_6031")["status"] == "ALIAS"


def test_rest_and_units():
    assert classify(hz=None)["status"] == "REST_MISSING"
    assert classify([1, "RESTFRQ", FREQ, ""], hz=None)["block"]
    assert classify(hz=1)["status"] == "UNKNOWN_TRANSITION"
    assert classify(hz=-1)["status"] == "REST_INVALID"
    assert classify([1, "RESTFRQ", FREQ, "[MHz]"])["status"] == "REST_INVALID"
    assert classify([0, "FREQ", FREQ + 1, ""])["status"] == "REST_CONFLICT"
    assert classify([1, "RESTFRQ", FREQ + 1, ""])["status"] == "REST_CONFLICT"
    assert classify([1, "FREQ1", FREQ, ""])["status"] == "REST_CONFLICT"
    assert classify([1, "FREQ1", FREQ, ""], [1, "FREQ2", FREQ + 1, ""])["status"] == "REST_CONFLICT"
    assert classify([0, "MOLECULE", "HI", ""])["status"] == "LABEL_CONFLICT"
    assert classify([1, "RDECL1", FREQ + 5, ""], [1, "FRQ_MID", 1, ""])["status"] == "MATCH"
    rule = dict(sub_cat="m_band", frequency_range=[FREQ, FREQ + 20], accepted_frequencies=[FREQ])
    assert classify(registry=validate({M: rule, "other": rule}))["status"] == "AMBIGUOUS"
    assert classify(registry=validate({"other": rule}))["status"] == "REGISTRY_CONFLICT"
    assert classify(registry=validate({M: rule}), hz=FREQ + 1)["status"] == "UNKNOWN_TRANSITION"


@pytest.fixture
def local(tmp_path, monkeypatch):
    state = tmp_path / "state"
    root = tmp_path / "fits"
    band = root / "109.871+2.114" / "m_band"
    band.mkdir(parents=True)
    for k, v in dict(ROOT=root, STATE=state, ALLOW_UPLOADS=1, ALLOW_REPLACEMENTS=1).items():
        monkeypatch.setenv("RT4_ARCHIVE_" + k, str(v))
    monkeypatch.setattr(pilot, "configure_log", lambda *_: None)
    return state, band


def report(state):
    pointer = json.loads((state / "molecule-current.json").read_bytes())
    path = state / ("molecule-" + pointer["id"]) / "manifest.json"
    return path, json.loads(path.read_bytes())


def execute(state, **kwargs):
    opts = dict(
        restore=None,
        source=None,
        observation=None,
        status=None,
        transition=None,
        band=None,
        apply=True,
        acknowledge_conflict=False,
        manifest=report(state)[0],
    )
    pilot.run("normalize-molecule", SimpleNamespace(**dict(opts, **kwargs)))


def test_refresh_and_review(local, monkeypatch):
    state, band = local
    path = amended(band, MOLECULE="misleading")
    original = path.read_bytes()
    amended(band, "missing.fits", MOLECULE=None)
    with fits.open(band / "missing.fits", mode="update") as h:
        del h[1].header["MOLECULE"]
    (band / "bad.fits").write_bytes(b"bad")
    pilot.run("molecule-report")
    _, first = report(state)
    assert first["counts"]["status"] == dict(MISMATCH=1, MISSING=1, READ_ERROR=1)
    assert not first["complete"]
    (band / "bad.fits").unlink()
    (band / "missing.fits").unlink()
    rules = state / "changed.yaml"
    rules.write_text('"changed": {sub_cat: m_band, frequency_range: [6652518000, 6684518000]}')
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(rules))
    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "read_observation", lambda *a, **k: pytest.fail("unexpected decode"))
        pilot.run("refresh")
    _, current = report(state)
    assert current["scan"]["reused"] == 1 and current["scan"]["removed"] == 2
    assert current["counts"]["status"] == {"REGISTRY_CONFLICT": 1}
    assert current["generation"] != first["generation"]
    assert path.read_bytes() == original
    assert molecule.cell("  =cmd").startswith("'")


def test_header_only_checksum_and_rollback(local):
    state, band = local
    path = band / "sample.fits"
    with fits.open(SAMPLES[0]) as hdus:
        for h in hdus:
            h.header["MOLECULE"] = "ch3oh 6668"
        hdus[1].header["RT4TUNE"] = 1
        hdus[1].header["RDECL1"] = 6668519000
        hdus[1].header["UNLISTED"] = "untouched"
        cols = [
            fits.Column(name=name, format=fmt, unit="Hz" if 7 <= i <= 13 else None)
            for i, (name, fmt) in enumerate(_TUNING_LAYOUT, 1)
        ]
        hdus.append(fits.BinTableHDU.from_columns(cols, nrows=4, name="RT4TUNE"))
        hdus.writeto(path, checksum=True)
    sidecar = band / "flagged_obs.dat"
    sidecar.write_bytes(b"sample.fits\n")
    original = path.read_bytes()
    old = FitsSpectrum(str(path))
    pilot.run("molecule-report")
    manifest, data = report(state)
    (item,) = data["products"]
    assert item["flagged"] and item["action"] == "eligible"
    with (manifest.parent / "report.csv").open() as stream:
        assert next(csv.DictReader(stream))["observation_id"] == item["observation_id"]
    execute(state, apply=False)
    assert original == path.read_bytes()
    execute(state, observation=[item["observation_id"]])
    after = FitsSpectrum(str(path))
    assert old.mjd == after.mjd
    np.testing.assert_array_equal(old.velocity_table, after.velocity_table)
    np.testing.assert_equal(
        old.get_integrated_flux_density(1205, 1252), after.get_integrated_flux_density(1205, 1252)
    )
    assert [r[:2] for r in molecule_write.inspect(path)] == [
        r[:2] for r in molecule_write.inspect(next(state.glob("index.zip.versions/*/*.fits")))
    ]
    (revised,) = report(state)[1]["products"]
    assert revised["status"] == "MATCH" and revised["flagged"] and revised["dataset"] == item["dataset"]
    assert revised["observation_id"] == item["observation_id"] and sidecar.read_bytes() == b"sample.fits\n"
    execute(state)
    (tx,) = (state / "index.zip.versions").iterdir()
    execute(state, restore=tx.name)
    assert path.read_bytes() == original


def test_other_line_authorization_and_stale(local, monkeypatch):
    state, band = local
    path = amended(band, MOLECULE="H2O 22235")
    original = path.read_bytes()
    pilot.run("molecule-report")
    manifest, data = report(state)
    assert data["products"][0]["action"] == "confirm"
    execute(state)
    assert path.read_bytes() == original
    with pytest.raises(ValueError):
        execute(state, acknowledge_conflict=True)
    with monkeypatch.context() as patch:
        patch.setenv("RT4_ARCHIVE_ALLOW_REPLACEMENTS", "0")
        with pytest.raises(ValueError, match="permissions"):
            execute(state)
    raw = manifest.read_bytes()
    manifest.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="Modified"):
        execute(state)
    manifest.write_bytes(raw)
    with archive_live.refresh_lock(state / "index.zip"), pytest.raises(ValueError, match="already running"):
        execute(state)
    path.touch()
    with pytest.raises(ValueError):
        execute(state, acknowledge_conflict=True, status=["OTHER_TRANSITION"])
    assert path.read_bytes() == original
    pilot.run("molecule-report")
    execute(state, acknowledge_conflict=True, status=["OTHER_TRANSITION"])
    assert report(state)[1]["counts"]["status"] == {"MATCH": 1}


def test_failure_mid_batch(local, monkeypatch):
    state, band = local
    for i, sample in enumerate(SAMPLES[:2]):
        with fits.open(sample) as h:
            h[1].header["MOLECULE"] = "legacy"
            h.writeto(band / f"{i}.fits")
    originals = {p: p.read_bytes() for p in band.iterdir()}
    pilot.run("molecule-report")
    install = archive_replacement.install

    def fail(*args, **kw):
        if not kw and args[1]["destination"].endswith("1.fits"):
            raise OSError("no space")
        install(*args, **kw)

    monkeypatch.setattr(archive_replacement, "install", fail)
    with pytest.raises(OSError, match="no space"):
        execute(state)
    assert all(p.read_bytes() == content for p, content in originals.items())
    assert (
        json.loads(next(state.glob("index.zip.versions/*/outcome.json")).read_bytes())["outcome"] == "rolled_back"
    )


def test_unknown_hdu_preserved_but_withheld(local):
    state, band = local
    source = band / "extra.fits"
    with fits.open(SAMPLES[0]) as h:
        h[1].header["MOLECULE"] = "legacy"
        h.append(fits.ImageHDU(np.arange(32), name="PRIVATE"))
        h.writeto(source, checksum=True)
    pilot.run("refresh")
    assert report(state)[1]["products"][0]["action"] == "blocked"
    target = state / "scratch.fits"
    molecule_write.patch(source, target, M)
    assert molecule_write.inspect(target)[2] == molecule_write.inspect(source)[2]


def test_interrupted_normalization_never_recovered_by_pilot_scan(local, monkeypatch):
    state, band = local
    path = amended(band, MOLECULE="legacy")
    before = path.read_bytes()
    pilot.run("molecule-report")
    install = archive_replacement.install

    class Interrupted(BaseException):
        pass

    def stop_after_swap(*args):
        install(*args)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(archive_replacement, "install", stop_after_swap)
        with pytest.raises(Interrupted):
            execute(state)
    changed = path.read_bytes()
    assert changed != before
    with pytest.raises(pilot.RefreshError, match="Pending archive transaction"):
        pilot.run("refresh")
    assert path.read_bytes() == changed and not (state / "molecule-current.json").exists()
    # Existing write-side recovery, under the exclusive publication lock.
    with archive_live.publication_lock(band.parents[1], state / "index.zip"):
        pass
    assert path.read_bytes() == before


def test_new_files_duplicate_identity_and_registry_recheck(local, monkeypatch):
    state, band = local
    src = amended(band, MOLECULE="legacy")
    pilot.run("molecule-report")
    first = report(state)[0]
    rules = state / "other.yaml"
    rules.write_text(molecule.registry_path().read_text() + "\n# new revision\n")
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(rules))
    with pytest.raises(ValueError):
        execute(state)
    (band / "duplicate.fits").write_bytes(src.read_bytes())
    pilot.run("refresh")
    _, data = report(state)
    assert data["scan"]["added"] == data["scan"]["reused"] == 1
    assert all(r["action"] == "blocked" for r in data["products"])
    with pytest.raises(ValueError):
        execute(state, manifest=first)


def test_partial_authorization_does_not_change_other_rows(local):
    state, band = local
    for i, sample in enumerate(SAMPLES[:2]):
        with fits.open(sample) as h:
            h[1].header["MOLECULE"] = "legacy"
            h.writeto(band / f"{i}.fits")
    pilot.run("molecule-report")
    before = (band / "1.fits").read_bytes()
    first = report(state)[1]["products"][0]
    execute(
        state,
        source=[first["source"]],
        transition=[M],
        status=["MISMATCH"],
        band=["m_band"],
        observation=[first["observation_id"]],
    )
    assert (band / "1.fits").read_bytes() == before
    assert report(state)[1]["counts"]["status"] == {"MISMATCH": 1, "MATCH": 1}


def test_primary_other_line_with_blank_spectrum():
    cards = [[0, "MOLECULE", M, ""], [1, "MOLECULE", "", ""], [1, "FREQ", 12178594730, "Hz"]]
    path = "source/x_band/a.fits"
    row = dict(path=path, header={"OBJECT": "source", "FREQ": 12178594730}, mjd_utc=59000.0, reasons=[])
    cache = {path: dict(row=row, audit=dict(cards=cards), stat=[])}
    entries = [dict(dataset_id="example", observations=[row], transition="CH3OH 12178")]
    (item,) = molecule.rows(cache, entries, {}, [], load_registry())
    assert (item["status"], item["action"]) == ("OTHER_TRANSITION", "confirm")
    assert item["missing_hdus"] == [1]
    options = SimpleNamespace(
        source=None,
        band=None,
        transition=None,
        status=None,
        observation=None,
        restore=None,
        acknowledge_conflict=False,
    )
    assert molecule_write.selection(options, [item], {}) == []


@pytest.mark.parametrize("blank", [None, "", "   "])
@pytest.mark.parametrize("hdu", [0, 2])
@pytest.mark.parametrize(
    "label,status",
    [
        (M, "MATCH"),
        ("CH3OH 6.7 GHz", "ALIAS"),
        ("ch3oh_6668", "COSMETIC"),
        ("legacy", "MISMATCH"),
        ("CH3OH 12178", "OTHER_TRANSITION"),
    ],
)
def test_one_declaration_and_missing_card(blank, hdu, label, status):
    extra = [hdu, "MOLECULE", label, ""]
    result = classify(extra, label=blank)
    assert result["missing_hdus"] == [1]
    assert result["status"] == ("OTHER_TRANSITION" if status == "OTHER_TRANSITION" else "MISSING")
    optional = [] if blank is None else [[hdu, "MOLECULE", blank, ""]]
    result = classify(*optional, label=label)
    assert result["missing_hdus"] == ([] if blank is None else [hdu])
    assert result["status"] == (status if blank is None or status == "OTHER_TRANSITION" else "MISSING")


@pytest.mark.parametrize("hdu", [0, 1, 2])
def test_repeated_or_conflicting_declarations(hdu):
    card = [hdu, "MOLECULE", "H2O", ""]
    for cards in ([card, card], [card, [hdu, "MOLECULE", "", ""]], [card, [(hdu + 1) % 3, "MOLECULE", M, ""]]):
        result = classify(*cards, label=None)
        assert result["status"] == "LABEL_CONFLICT" and result["block"]


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_withheld_primary_conflict(local, blank):
    state, band = local
    x = band.parent / "x_band"
    x.mkdir()
    path = x / "test.fits"
    with fits.open(SAMPLES[0]) as h:
        h[0].header["MOLECULE"] = M
        if blank is None:
            del h[1].header["MOLECULE"]
        else:
            h[1].header["MOLECULE"] = blank
        h[1].header["FREQ"] = h[1].header["RESTFRQ"] = 12178594730
        h.writeto(path)
    original = path.read_bytes()
    pilot.run("molecule-report")
    (item,) = report(state)[1]["products"]
    assert item["status"] == "OTHER_TRANSITION" and item["missing_hdus"] == [1]
    assert item["action"] == "blocked"
    execute(state)
    assert path.read_bytes() == original


def test_tuning_extension_and_old_policy(local, monkeypatch):
    state, band = local
    path = band / "test.fits"
    with fits.open(SAMPLES[0]) as h:
        h[1].header["MOLECULE"] = "CH3OH 12178"
        h[1].header["RT4TUNE"] = 1
        cols = [
            fits.Column(name=name, format=fmt, unit="Hz" if 7 <= i <= 13 else None)
            for i, (name, fmt) in enumerate(_TUNING_LAYOUT, 1)
        ]
        h.append(fits.BinTableHDU.from_columns(cols, nrows=4, name="RT4TUNE"))
        h[2].header["MOLECULE"] = " "
        h.writeto(path, checksum=True)
    original = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(molecule, "SCHEMA", "rt4-molecule-1")
        pilot.run("molecule-report")
    with pytest.raises(ValueError, match="Refresh the review"):
        execute(state, status=["OTHER_TRANSITION"], acknowledge_conflict=True)
    pilot.run("molecule-report")
    (item,) = report(state)[1]["products"]
    assert item["missing_hdus"] == [2] and item["action"] == "confirm"
    execute(state)
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="Explicit acknowledgment"):
        molecule_write.prepare(band.parents[1], state, state, item, load_registry(), None)
    execute(state, observation=[item["observation_id"]], acknowledge_conflict=True)
    with fits.open(path) as h:
        assert "MOLECULE" not in h[0].header
        assert h[1].header["MOLECULE"] == h[2].header["MOLECULE"] == M
    assert report(state)[1]["counts"]["status"] == {"MATCH": 1}
