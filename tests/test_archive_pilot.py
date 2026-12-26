import gzip
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
import pytest

from rt4_online.archive_pilot import main, run
from test_viewer import SAMPLES, amended


def read(output, name):
    return json.loads((output / f"{name}.json").read_text())


def test_exact_labels_and_verified_lines_with_legacy_rounding(tmp_path):
    root = tmp_path / "input"
    m = root / "109.871+2.114" / "m_band"
    x = m.with_name("x_band")
    m.mkdir(parents=True)
    x.mkdir()
    newer = copyfile(SAMPLES[-1], m / SAMPLES[-1].name)
    older = amended(m, name="old.fits", FRQ_MID=6667.111)
    amended(m, name="different.fits", OBJECT="CepA")
    amended(x, name="other.fit", MOLECULE="CH3OH 12178", FREQ=12178595000, RESTFRQ=12178595000)
    (m / "flagged_obs.dat").write_text(newer.name)

    output = tmp_path / "reports"
    summary = run(root, output)
    assert summary["candidate_files"] == 4 and summary["auxiliary_files"] == 1
    manifest = read(output, "manifest")
    assert "HDU 1" in manifest["provenance"]["source_label"]
    assert [(d["object"], d["transition"]) for d in manifest["datasets"]] == [
        ("CepA", "CH3OH 6668"), ("cepa", "CH3OH 12178"), ("cepa", "CH3OH 6668"),
    ]
    dataset = manifest["datasets"][-1]
    assert dataset["flag_file"] == {
        "path": "109.871+2.114/m_band/flagged_obs.dat",
        "size_bytes": len(newer.name), "sha256": sha256(newer.name.encode()).hexdigest(),
    }
    assert all("flag_file" not in other for other in manifest["datasets"][:-1])
    issue, = read(output, "review")["flag_files"]
    assert issue["dataset_id"] == manifest["datasets"][0]["dataset_id"]
    assert "Shared directory" in issue["reason"]
    assert dataset["physical_source_id"] is None
    assert dataset["observation_count"] == 2
    assert dataset["rest_frequencies_hz"] == [6668518000, 6668518070]
    assert dataset["first_mjd_utc"] == FitsSpectrum(str(older)).mjd
    assert dataset["last_mjd_utc"] == FitsSpectrum(str(newer)).mjd
    assert [r["path"] for r in dataset["observations"]] == [
        p.relative_to(root).as_posix() for p in (older, newer)]
    assert read(output, "review")["multiple_labels"] == {
        "109.871+2.114/m_band": {"cepa": 2, "CepA": 1}}
    # Adding a member changes membership without changing the dataset key.
    amended(m, name="another.fits", AZ=21)
    run(root, tmp_path / "expanded")
    assert read(tmp_path / "expanded", "manifest")["datasets"][-1]["dataset_id"] == dataset["dataset_id"]


def test_conflicts_missing_cards_and_unreadable_inputs_are_reviewed(tmp_path):
    root = tmp_path / "input"
    x = root / "source" / "x_band"
    x.mkdir(parents=True)
    amended(x, name="old_AVR.fits", FREQ=12178594730, RESTFRQ=12178594730)
    amended(root, name="rest.fits", RESTFRQ=12178595000)
    amended(root, name="pol.fits", FREQ1=6668518070, FREQ2=12178595000)
    amended(root, name="unknown.fits", MOLECULE="UNKNOWN")
    amended(root, name="alias_58739554_AVR.fits")
    amended(root, name="time.fits", TIME="2019-09-11T00:00:00")
    amended(root, name="scale.fits", TIMESYS="TAI")
    for key in ("OBJECT", "DATE-OBS", "FREQ", "MOLECULE"):
        with fits.open(SAMPLES[0]) as hdus:
            del hdus[1].header[key]
            hdus.writeto(root / f"{key}.fits")
    with fits.open(SAMPLES[0]) as hdus:
        hdus[1].header.append(("OBJECT", "other"))
        hdus.writeto(root / "duplicate.fits")
    with fits.open(SAMPLES[0]) as hdus:
        hdus[0].header["OBJECT"] = "other"
        hdus.writeto(root / "primary.fits")
    (root / "broken.fits").write_bytes(b"not a FITS file")
    output = tmp_path / "reports"
    summary = run(root, output)
    assert summary["review_files"] == 12 and summary["fits_files"] == 14
    recovered = read(output, "manifest")["datasets"]
    assert {d["transition"] for d in recovered} == {"CH3OH 12178", "CH3OH 6668"}
    assert all("Historical MOLECULE" in str(d["observations"][0]["warnings"]) for d in recovered)
    errors = {row["path"]: " ".join(row["reasons"]) for row in read(output, "review")["files"]}
    for key in ("OBJECT", "DATE-OBS", "FREQ", "MOLECULE"):
        assert key in errors[f"{key}.fits"] and "missing" in errors[f"{key}.fits"]
    for path, issue in [
        ("rest.fits", "RESTFRQ"), ("pol.fits", "FREQ2"), ("time.fits", "TIME"),
        ("scale.fits", "TIMESYS"), ("alias_58739554_AVR.fits", "Filename label"),
        ("primary.fits", "HDU 0 OBJECT"), ("duplicate.fits", "Repeated"),
        ("broken.fits", "Unreadable"),
    ]:
        assert issue in errors[path]


def test_cross_directory_label_is_not_merged(tmp_path):
    root = tmp_path / "input"
    for name in ("source1", "source2"):
        band = root / name / "m_band"
        band.mkdir(parents=True)
        amended(band, OBJECT="hh4", AZ=len(name) + int(name[-1]))
    output = tmp_path / "reports"
    assert run(root, output)["review_files"] == 2
    review = read(output, "review")
    assert review["multiple_locations"] == {"hh4": ["source1", "source2"]}
    assert all("multiple source directories" in row["reasons"][0] for row in review["files"])


def test_same_mjd_copies_order_hashes_and_reproducibility(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    original = copyfile(SAMPLES[0], root / "z.fits")
    copyfile(original, root / "a.fits")
    amended(root, name="b.fits", AZ=1.5)
    compressed = root / "c.FITS.gz"
    compressed.write_bytes(gzip.compress(original.read_bytes()))
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.iterdir()}
    first, second = tmp_path / "one", tmp_path / "two"
    for output in (first, second):
        main(["--dry-run", "--root", str(root), "--output-dir", str(output)])
    assert before == {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.iterdir()}
    assert {p.name: p.read_bytes() for p in first.iterdir()} == {
        p.name: p.read_bytes() for p in second.iterdir()}
    dataset, = read(first, "manifest")["datasets"]
    assert dataset["first_mjd_utc"] == dataset["last_mjd_utc"]
    assert dataset["observation_count"] == 4
    assert [r["path"] for r in dataset["observations"]] == sorted(before)
    for row in dataset["observations"]:
        raw = before[row["path"]][1]
        assert row["size_bytes"] == len(raw) and row["sha256"] == sha256(raw).hexdigest()
    assert read(first, "copies") == [
        {"sha256": sha256(original.read_bytes()).hexdigest(), "paths": ["a.fits", "z.fits"]}]


def test_cli_requires_explicit_dry_run_and_rejects_unsafe_destinations(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    copyfile(SAMPLES[0], outside / "external.fits")
    (root / "link.fits").symlink_to(outside / "external.fits")
    (root / "folder").symlink_to(outside, target_is_directory=True)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    for args in (["--root", str(root)], ["--dry-run"], ["--root", str(root), "--apply"],
                 ["--root", str(alias), "--dry-run"]):
        with pytest.raises(SystemExit):
            main(args)
    for output in (root, root / "new", alias / "new", outside):
        with pytest.raises(SystemExit):
            main(["--dry-run", "--root", str(root), "--output-dir", str(output)])
    assert not (root / "new").exists()
    output = tmp_path / "reports"
    summary = run(root, output)
    assert summary["fits_files"] == 0 and summary["skipped_entries"] == 2
    assert {r["path"] for r in read(output, "review")["skipped"]} == {"folder", "link.fits"}


def test_multidirectory_candidate_does_not_inherit_first_sidecar(tmp_path):
    root = tmp_path / "input"
    for name in ("left", "right"):
        folder = root / name
        folder.mkdir(parents=True)
        copyfile(SAMPLES[0], folder / "same.fits")
    (root / "left/flagged_obs.dat").write_text("same.fits")
    output = tmp_path / "reports"
    run(root, output)
    entry, = read(output, "manifest")["datasets"]
    assert "flag_file" not in entry
    assert any(r.get("dataset_id") == entry["dataset_id"] and "multiple directories" in r["reason"]
               for r in read(output, "review")["flag_files"])


def test_tuning_extension_is_bounded_and_never_a_spectrum(tmp_path):
    import os
    from rt4_online.archive_pilot import _TUNING_LAYOUT, read_observation
    from rt4_online.datasets import load_dataset, ViewerError

    with fits.open(SAMPLES[0]) as hdus:
        original = FitsSpectrum(str(SAMPLES[0]))
        hdus[1].header["RT4TUNE"] = 1
        hdus[1].header["SIDE1"] = "LSB"
        columns = [fits.Column(name=name, format=fmt, unit="Hz" if 7 <= i <= 13 else None)
                   for i, (name, fmt) in enumerate(_TUNING_LAYOUT, 1)]
        hdus.append(fits.BinTableHDU.from_columns(columns, nrows=4, name="RT4TUNE"))
        hdus.writeto(tmp_path / "valid.fits")
        hdus[-1].columns["FVIDEO"].unit = "MHz"
        hdus.writeto(tmp_path / "units.fits")
        hdus[-1].columns["FVIDEO"].unit = "Hz"
        hdus[-1].name = "UNEXPECTED"
        hdus.writeto(tmp_path / "wrong.fits")
        hdus[-1].name = "RT4TUNE"
        hdus[-1].columns.change_name("FVIDEO", "OTHER")
        hdus.writeto(tmp_path / "fields.fits")
        hdus.append(fits.ImageHDU())
        hdus.writeto(tmp_path / "extra.fits")
    source = tmp_path / "valid.fits"
    (tmp_path / "truncated.fits").write_bytes(source.read_bytes()[:-80])
    fd = os.open(tmp_path, os.O_DIRECTORY)
    try:
        def inspect(name):
            return read_observation(fd, Path(name + ".fits"), tmp_path / "stage", strict=True,
                                    upload_limit=4 * 1024**2)
        assert not inspect("valid")["reasons"]
        for name in ("extra", "wrong", "fields", "units", "truncated"):
            assert inspect(name)["reasons"]
    finally:
        os.close(fd)
    n = len(original.velocity_table)
    current = load_dataset([source], max_samples=n)._spectra[0]
    assert current.viewer_properties["SIDE1"] == "LSB"
    for key in ("velocity_table", "lhc_tab", "rhc_tab"):
        assert getattr(current, key).tobytes() == getattr(original, key).tobytes()
    with pytest.raises(ViewerError):
        load_dataset([source], max_samples=n-1)
