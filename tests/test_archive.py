"""Archive admission uses disposable FITS and a small pinned pilot entry."""

from hashlib import sha256
import json
from shutil import copyfile

from astropy.io import fits
import pytest

from rt4_simple_fits_viewer import archive, create_app
from rt4_simple_fits_viewer.archive_pilot import run
from test_viewer import SAMPLES, dataset_url, upload


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    root = tmp_path / "readonly"
    band = root / "107.29+5.64" / "m_band"
    band.mkdir(parents=True)
    for name, az in (("b.fits", 2), ("a.fits", 1)):
        with fits.open(SAMPLES[0]) as hdus:
            hdus[1].header["OBJECT"] = "g107p29"
            hdus[1].header["AZ"] = az
            hdus.writeto(band / name)
    (band / "flagged_obs.dat").write_text("a.fits\n")
    output = tmp_path / "reports"
    run(root, output)
    manifest = output / "manifest.json"
    entry, = json.loads(manifest.read_text())["datasets"]
    assert entry["dataset_id"] == archive.PILOT_ID
    encoded = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()
    monkeypatch.setattr(archive, "PILOT_SHA256", sha256(encoded).hexdigest())
    monkeypatch.setattr(archive, "PILOT_COUNT", 2)
    # This file is outside the manifest and must never be discovered.
    (band / "extra.fits").write_bytes(b"unlisted")
    return dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_MANIFEST=manifest,
                ARCHIVE_DATASETS=[archive.PILOT_ID])


def open_request(client, **changes):
    with client.session_transaction() as session:
        form = dict(csrf=session["csrf"], revision="", dataset_id=archive.PILOT_ID)
    return client.post("/archive/open", data={**form, **changes})


def test_disabled_and_incomplete_archive(tmp_path):
    client = create_app().test_client()
    page = client.get("/").data
    assert b'open-archive' not in page and b'archive.js' not in page
    assert open_request(client).status_code == 404
    assert upload(client, SAMPLES[0]).status_code == 303
    with pytest.raises(archive.ArchiveConfigError, match="together"):
        create_app(config={"ARCHIVE_ROOT": tmp_path})


def test_archive_is_session_owned_and_only_opens_the_allowlisted_id(pilot):
    app = create_app(config=pilot)
    client = app.test_client()
    page = client.get("/").data
    assert b"G107 / 6.7 GHz" in page and str(pilot["ARCHIVE_ROOT"]).encode() not in page
    assert open_request(client, dataset_id="not-listed").status_code == 404
    assert open_request(client, dataset_id=[archive.PILOT_ID, "another"]).status_code == 404
    assert open_request(client, csrf="wrong").status_code == 403
    assert open_request(client, revision="stale").status_code == 409
    assert client.post("/archive/open", json={"dataset_id": archive.PILOT_ID}).status_code == 415
    assert open_request(client).json == {"location": "/"}
    url = dataset_url(client)
    observations = client.get(url).json["observations"]
    assert [r["filename"] for r in observations] == ["a.fits", "b.fits"]
    assert observations[0]["mjd"] == observations[1]["mjd"]
    assert observations[0]["id"] != observations[1]["id"]
    assert str(pilot["ARCHIVE_ROOT"]).encode() not in client.get(url).data
    assert app.test_client().get(url).status_code == 404
    assert open_request(client).status_code == 409
    assert dataset_url(client) == url
    revision = url.rsplit("/", 1)[-1]
    assert open_request(client, revision=revision).status_code == 200
    assert dataset_url(client) != url


def test_manifest_is_cached_and_member_reads_are_deferred(pilot, monkeypatch):
    with monkeypatch.context() as patch:
        def unexpected_open(member):
            pytest.fail(f"Opened {member.filename} before selection")

        patch.setattr(archive.ArchiveMember, "_open", unexpected_open)
        client = create_app(config=pilot).test_client()
        pilot["ARCHIVE_MANIFEST"].unlink()
        assert client.get("/").status_code == 200
        assert open_request(client, dataset_id="not-listed").status_code == 404
    assert open_request(client).status_code == 200
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("issue", ["missing", "content", "size", "link", "parent-link"])
def test_failed_archive_open_preserves_workspace(pilot, tmp_path, issue):
    band = pilot["ARCHIVE_ROOT"] / "107.29+5.64" / "m_band"
    path = band / "b.fits"
    app = create_app(config=pilot)
    client = app.test_client()
    client.get("/")
    assert upload(client, SAMPLES[0]).status_code == 303
    current = dataset_url(client)
    before = client.get(current).json
    if issue == "missing":
        path.unlink()
    elif issue == "content":
        copyfile(band / "a.fits", path)  # valid FITS of the same size
    elif issue == "size":
        path.write_bytes(b"short")
    elif issue == "link":
        external = path.rename(tmp_path / "outside.fits")
        path.symlink_to(external)
    else:
        external = band.rename(tmp_path / "outside")
        band.symlink_to(external, target_is_directory=True)
    response = open_request(client, revision=current.rsplit("/", 1)[-1])
    assert response.status_code == 409
    assert response.json["error"]["code"] == "archive_member"
    assert str(tmp_path).encode() not in response.data
    if issue == "content":
        assert "SHA-256" in response.json["error"]["message"]
    assert dataset_url(client) == current
    assert client.get(current).json == before
    assert client.get(before["observations"][0]["spectrum_url"]).status_code == 200


@pytest.mark.parametrize("limit", ["FITS_MAX_FILES", "FITS_MAX_BYTES", "FITS_MAX_SAMPLES"])
def test_archive_obeys_load_limits(pilot, limit):
    client = create_app(config={**pilot, limit: 1}).test_client()
    client.get("/")
    assert open_request(client).status_code == 413
    assert dataset_url(client) == ""


def test_invalid_config_and_manifest_fail_at_startup(pilot):
    for changes in ({"ARCHIVE_DATASETS": ["not-listed"]}, {"ARCHIVE_DATASETS": []},
                    {"ARCHIVE_ROOT": pilot["ARCHIVE_MANIFEST"]}, {"ARCHIVE_MANIFEST": "missing.json"}):
        with pytest.raises(archive.ArchiveConfigError):
            create_app(config={**pilot, **changes})
    manifest = pilot["ARCHIVE_MANIFEST"]
    original = manifest.read_text()
    for bad in ("{", "{}", "null", original.replace("pilot-v1", "pilot-v2")):
        manifest.write_text(bad)
        with pytest.raises(archive.ArchiveConfigError):
            create_app(config=pilot)
    for field, value in (("observation_count", 1), ("object", "g107p29m"),
                         ("transition", "CH3OH 12178"), ("dataset_id", "unlisted")):
        doc = json.loads(original)
        doc["datasets"][0][field] = value
        manifest.write_text(json.dumps(doc))
        with pytest.raises(archive.ArchiveConfigError):
            create_app(config=pilot)
    doc = json.loads(original)
    doc["datasets"][0]["observations"].reverse()
    manifest.write_text(json.dumps(doc))
    with pytest.raises(archive.ArchiveConfigError, match="ordering"):
        create_app(config=pilot)


@pytest.mark.parametrize("path", ["/outside.fits", "dir/../../outside.fits", "../file", "dir\\file"])
def test_reject_unsafe_manifest_path(pilot, path):
    manifest = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(manifest.read_text())
    doc["datasets"][0]["observations"][0]["path"] = path
    manifest.write_text(json.dumps(doc))
    with pytest.raises(archive.ArchiveConfigError, match="relative path"):
        create_app(config=pilot)
