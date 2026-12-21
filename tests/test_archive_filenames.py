"""Live filename provenance is independent of scientific admission, pins and upload review."""

from hashlib import sha256
from zipfile import ZipFile

from astropy.io import fits
import pytest

from rt4_online import archive_live, archive_pilot, create_app
from rt4_online.archive import FILENAME_MISMATCH
from rt4_online.archive_live import refresh
from science_response import read_science
from test_archive import digest, entries, open_request, pilot
from test_archive_collections import OTHER, variant
from test_archive_import import Client
from test_archive_live import KEY, document, tree
from test_archive_pilot import read
from test_archive_write import Session, operator, pilot_app
from test_viewer import SAMPLES, amended, dataset_url


@pytest.mark.parametrize("filename", ["CepA_58739554.fits", "cepaL_58739554_AVR.fits", "g109p87_58739noedt.fits"])
def test_original_labels_and_metadata(tree, filename):
    root, index, band = tree
    path = variant(band / filename, "cepa", 2)
    raw = path.read_bytes()
    refresh(root, index)
    entry = document(index, "datasets/" + KEY)
    row = next(r for r in entry["observations"] if r["path"].endswith(filename))
    assert row["warnings"] == [FILENAME_MISMATCH] and "reasons" not in row
    assert row["filename_label"] == filename.split("_")[0] and row["header"]["OBJECT"] == "cepa"
    assert row["sha256"] == sha256(raw).hexdigest()
    user = Session(operator(tree))
    data = user.client.get(user.url).json
    item = next(o for o in data["observations"] if o["filename"] == filename)
    single = read_science(user.client, item["spectrum_url"])
    assert single["metadata"]["Archive provenance"] == FILENAME_MISMATCH
    assert single["metadata"]["Filename label"] == row["filename_label"]
    assert single["metadata"]["OBJECT"] == item["source"] == "cepa"
    assert FILENAME_MISMATCH not in single["warnings"] and path.read_bytes() == raw


def test_migration_reuses_cache_and_retains_independent_failures(tree, tmp_path, monkeypatch):
    root, index, band = tree
    variant(band / "old_123456.fits", "CepA", 2)
    variant(band / "old_123457.fits", "CepA", 3, RESTFRQ=1)
    variant(band / "old_123458.fits", "Other", 4, FREQ=12178595000, RESTFRQ=12178595000)
    other = root / "23.1-1" / "m_band"
    variant(other / "old_123459.fits", "Other")
    # Simulate the A.3.2 publication with the strict shared reader's original reasons.
    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "live_validation", lambda row: row)
        assert refresh(root, index)["review_files"] == 4
    app = operator(tree)
    before = Session(app)
    manifest = before.client.get(before.url).json
    old_entry = document(index, "datasets/" + KEY)
    previous = document(index, "review")["files"]
    assert all(FILENAME_MISMATCH in r["reasons"] for r in previous)
    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "read_observation", lambda *a, **k: pytest.fail("Decoded unchanged FITS"))
        stats = refresh(root, index)
        assert stats["published"] and stats["reused"] == 6 and stats["scanned"] == 0
        assert stats["cached_frame_checks"] == 4
        assert stats["candidate_files"] == 3 and stats["review_files"] == 3
        published = index.read_bytes()
        again = refresh(root, index)
        assert not again["published"] and again["cached_frame_checks"] == 0
        assert index.read_bytes() == published
    assert old_entry == document(index, "datasets/" + KEY)
    assert before.client.get(before.url).json == manifest
    assert len(Session(app, [KEY, OTHER]).dataset.observation_ids) == 2
    remaining = document(index, "review")["files"]
    assert all(r["warnings"] == [FILENAME_MISMATCH] for r in remaining)
    assert {r["path"]: r["reasons"] for r in remaining} == {
        r["path"]: [issue for issue in r["reasons"] if issue != FILENAME_MISMATCH]
        for r in previous if len(r["reasons"]) > 1}
    cold = tmp_path / "cold.zip"
    assert refresh(root, cold)["scanned"] == 6
    with ZipFile(index) as migrated, ZipFile(cold) as fresh:
        assert set(migrated.namelist()) == set(fresh.namelist())
        for name in migrated.namelist():
            if name != "index.json":
                assert migrated.read(name) == fresh.read(name)
    assert document(index)["datasets"] == document(cold)["datasets"]


def test_old_cache_omitted_frame_contradictions(tree, tmp_path, monkeypatch):
    root, index, band = tree
    with fits.open(SAMPLES[0]) as hdus:
        hdus[1].header["RADESYS"] = "ICRS"
        hdus.writeto(band / "old_123456.fits")
        hdus[0].header["RADECSYS"] = "FK4"
        hdus.writeto(band / "old_123457.fits")
        hdus[1].header.append(("RADESYS", "ICRS"))
        hdus[1].header["RESTFRQ"] = 42
        hdus.writeto(band / "old_123458.fits")
    with monkeypatch.context() as patch:
        patch.setattr(archive_pilot, "with_source_frames", lambda hdus, row: row)
        patch.setattr(archive_live, "live_validation", lambda row: row)
        assert refresh(root, index)["review_files"] == 3
    before = index.read_bytes()
    with monkeypatch.context() as patch:
        stage_file = archive_pilot.stage_file

        def unexpected_digest(directory, name, stage, observed):
            staged = stage_file(directory, name, stage, observed)
            observed["sha256"] = "0" * 64
            return staged

        patch.setattr(archive_pilot, "stage_file", unexpected_digest)
        with pytest.raises(ValueError, match="Cached FITS changed"):
            refresh(root, index)
    assert index.read_bytes() == before
    stats = refresh(root, index)
    assert stats["scanned"] == 0 and stats["cached_frame_checks"] == 3
    rejected, repeated = document(index, "review")["files"]
    assert "Repeated HDU 1 RADESYS card" in repeated["reasons"]
    assert "RESTFRQ" in str(repeated["reasons"])
    assert rejected["reasons"] == ["Contradictory celestial reference frames."]
    assert rejected["warnings"] == [FILENAME_MISMATCH]
    assert rejected["primary"]["RADECSYS"] == "FK4" and rejected["header"]["RADESYS"] == "ICRS"
    cold = tmp_path / "cold.zip"
    assert refresh(root, cold)["candidate_files"] == 3
    for key in ("review", "cache", "datasets/" + KEY):
        assert document(index, key) == document(cold, key)


@pytest.mark.parametrize("cards,issue", [
    ({"OBJECT": None}, "OBJECT"), ({"OBJECT": " "}, "OBJECT"), ({"OBJECT": "UNKNOWN"}, "Unresolved OBJECT"),
    ({"OBJECT": 4}, "OBJECT"), ({"TIME": "2000-01-01"}, "TIME disagrees"),
    ({"DATE-OBS": "invalid"}, "DATE-OBS"), ({"FREQ1": 123}, "Incomplete FREQ1"),
    ({"HIERARCH GRIDMATCH": False}, "Polarization grid conflict"),
    ({"RESTFRQ": 42}, "RESTFRQ"), ({"MOLECULE": "UNKNOWN"}, "Unknown molecular"),
    ({"MOLECULE": "CH3OH 12178", "FREQ": 12178595000, "RESTFRQ": 12178595000},
     "Incorrect archive subdirectory"),
])
def test_filename_never_overrides_science(tree, cards, issue):
    root, index, band = tree
    with fits.open(SAMPLES[0]) as hdus:
        for key, value in cards.items():
            if value is None:
                del hdus[1].header[key]
            else:
                hdus[1].header[key] = value
        hdus.writeto(band / "different_123456.fits")
    assert refresh(root, index)["candidate_files"] == 2
    rejected, = document(index, "review")["files"]
    assert issue in str(rejected["reasons"])
    assert FILENAME_MISMATCH not in rejected["reasons"]
    assert rejected["filename_label"] == "different"


def test_contradictory_hdus_malformed_fits_and_unsafe_flags(tree):
    root, index, band = tree
    with fits.open(SAMPLES[0]) as hdus:
        hdus[0].header["OBJECT"] = "different"
        hdus.writeto(band / "other_123456.fits")
    with fits.open(SAMPLES[0]) as hdus:
        hdus[0].header["SRC_RA"] = "04h05m06s"
        hdus.writeto(band / "other_123459.fits")
    (band / "other_123457.fits").write_bytes(b"not FITS")
    nested = band / "old"
    variant(nested / "other_123458.fits", "CepA")
    (nested / "flagged_obs.dat").write_text("other_123458.fits")
    stats = refresh(root, index)
    assert stats["review_files"] == 3 and stats["withheld_datasets"] == 1
    assert set(document(index)["datasets"]) == {KEY}
    review = document(index, "review")
    assert "HDU 0 OBJECT disagrees" in str(review["files"])
    assert "HDU 0 SRC_RA disagrees" in str(review["files"])
    assert "Unsafe or ambiguous flag file" in str(review["flag_files"])


def test_combined_flags_and_exports(tree):
    root, index, band = tree
    flagged = variant(band / "first_123456.fits", "CepA", 2)
    active = variant(band / "second_123457.fits", "CepA", 3)
    path = band / "flagged_obs.dat"
    original = b"# keep\r\na.fits\nold/first_123456.fits\r\nunknown\n"
    path.write_bytes(original)
    refresh(root, index)
    app = operator(tree)
    assert Session(app, OTHER).dataset._spectra[0].fits_original_fname == active.name
    joined = Session(app, [KEY, OTHER])
    rows = joined.flags()["observations"]
    assert [r["filename"] for r in rows if r["archived"]] == ["a.fits", flagged.name]
    data = joined.client.get(joined.url).json
    assert [r["filename"] for r in data["observations"]] == ["b.fits", active.name]
    with joined.client.post(data["export_urls"]["spectrum"],
                            json=dict(format="csv", selection=[data["observations"][1]["id"]])) as result:
        assert result.status_code == 200 and active.stem in result.headers["Content-Disposition"]
    joined.edit(0, 3)
    assert path.read_bytes() == original and joined.flags()["restored"] == 1
    assert joined.apply().status_code == 200
    assert path.read_bytes() == b"# keep\r\na.fits\nunknown\nsecond_123457.fits\n"
    assert not refresh(root, index)["published"]
    assert Session(app, OTHER).dataset._spectra[0].fits_original_fname == flagged.name


def test_strict_staging_and_exact_replacement(tree, tmp_path):
    root, index, band = tree
    original = variant(band / "cepa_123456.fits", "CepA", 2)
    old = original.read_bytes()
    refresh(root, index)
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=True)
    try:
        user = Client(app)
        duplicate = user.add(original)
        collision = user.add(variant(tmp_path / original.name, "cepa", 2))
        mismatch = user.add(variant(tmp_path / "old_123456.fits", "CepA", 3))
        new = user.add(variant(tmp_path / "wrong_123456.fits", "new", 3))
        wrong = user.add(variant(tmp_path / "wrong_123457.fits", "CepA", 2, AZ=1))
        checked = {r["id"]: r for r in user.review()}
        assert checked[duplicate]["status"] == "Duplicate"
        assert checked[collision]["status"] == "Filename conflict"
        for key in (mismatch, new, wrong):
            assert FILENAME_MISMATCH in checked[key]["blockers"]
        for key in checked:
            assert user.confirm(key, confirm="replace").status_code == 422
        assert original.read_bytes() == old
        user.remove()
        reviewed = Client(app)
        fresh = variant(tmp_path / "CepA_123457.fits", "CepA", 2, AZ=3)
        key = reviewed.add(fresh)
        row, = reviewed.review()
        assert row["status"] == "Replacement available" and row["renamed"]
        assert row["destination"] == original.relative_to(root).as_posix()
        assert reviewed.confirm(key, confirm="replace").status_code == 200
        assert original.read_bytes() == fresh.read_bytes() and not (band / fresh.name).exists()
        assert next(tmp_path.glob("index.zip.versions/*/*.fits")).read_bytes() == old
        assert document(index, "datasets/" + OTHER)["observations"][0]["warnings"] == [FILENAME_MISMATCH]
    finally:
        app.extensions["imports"].close()


def test_pinned_inventory_remains_strict(pilot, tmp_path):
    root = pilot["ARCHIVE_ROOT"]
    before = entries(pilot)
    # This fixture adds an unpinned sidecar after approval. Keep it identical in both dry runs.
    baseline = tmp_path / "baseline"
    archive_pilot.run(root, baseline)
    amended(root / "example/m_band", name="old_123456.fits", OBJECT="Alpha")
    report = tmp_path / "regenerated"
    archive_pilot.run(root, report)
    assert FILENAME_MISMATCH in str(read(report, "review"))
    assert [digest(d) for d in read(report, "manifest")["datasets"]] == [
        digest(d) for d in read(baseline, "manifest")["datasets"]]
    client = create_app(config=pilot).test_client()
    client.get("/")
    assert open_request(client, before[0]["dataset_id"]).status_code == 200
    assert len(client.get(dataset_url(client)).json["observations"]) == 2
