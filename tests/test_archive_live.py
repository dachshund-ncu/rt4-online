"""Incremental, read-only live archive checks against disposable trees."""

import json
import os
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

import pytest

from rt4_simple_fits_viewer import archive, archive_live, archive_pilot, create_app
from rt4_simple_fits_viewer.archive_live import refresh
from rt4_simple_fits_viewer.archive_pilot import dataset_id
from test_archive import open_request
from test_viewer import SAMPLES, amended, dataset_url, mutation


KEY = dataset_id("cepa", "CH3OH 6668")


def document(index, name="index"):
    with ZipFile(index) as generation:
        return json.loads(generation.read(name + ".json"))


def config(root, index, enabled=(KEY,)):
    return dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLED=enabled)


@pytest.fixture
def tree(tmp_path):
    root, index = tmp_path / "input", tmp_path / "index.zip"
    band = root / "109.871+2.114" / "m_band"
    band.mkdir(parents=True)
    copyfile(SAMPLES[0], band / "a.fits")
    copyfile(SAMPLES[1], band / "b.fits")
    (band / "flagged_obs.dat").write_text("a.fits\n")
    assert refresh(root, index)["scanned"] == 2
    return root, index, band


def test_refresh_preserves_workspace_and_reopens_new_generation(tree, monkeypatch):
    root, index, band = tree
    client = create_app(config=config(root, index)).test_client()
    assert "2 indexed observations" in client.get("/archive").text
    assert open_request(client, KEY).status_code == 200
    old = dataset_url(client)
    assert [r["filename"] for r in client.get(old).json["observations"]] == ["b.fits"]
    # A session override restores a.fits and remains local to this revision.
    assert mutation(client, old + "/archive-flags").status_code == 200
    old = dataset_url(client)
    revision = old.rsplit("/", 1)[-1]
    before = client.get(old).json
    nested = band / "run" / "subdir"
    nested.mkdir(parents=True)
    copyfile(SAMPLES[-1], band / "direct.fits")
    copyfile(SAMPLES[-1], nested / "nested.fits")
    (band / "bad.fits").write_bytes(b"not fits")
    assert "direct.fits" not in client.get("/archive").text
    stats = refresh(root, index)
    assert (stats["scanned"], stats["reused"], stats["review_files"]) == (3, 2, 1)
    assert "Unreadable" in document(index, "review")["files"][0]["reasons"][0]
    with monkeypatch.context() as patch:
        patch.setattr(archive.ArchiveFile, "_open", lambda member: pytest.fail(member.filename))
        page = client.get("/archive").text
        assert "4 indexed observations" in page and "Live index" in page
        assert page.index("nested.fits") < page.index("direct.fits")
        assert "subdir" not in page and "bad.fits" not in page and revision in page
        assert dataset_url(client) == old and client.get(old).json == before
    assert open_request(client, KEY, revision=revision).status_code == 200
    new = dataset_url(client)
    assert new != old
    rows = client.get(new).json["observations"]
    assert [r["filename"] for r in rows] == ["b.fits", "direct.fits", "nested.fits"]
    assert rows[-1]["mjd"] == rows[-2]["mjd"] and rows[-1]["id"] != rows[-2]["id"]
    flags = client.get(new + "/archive-flags").json["observations"]
    assert [r["filename"] for r in flags if r["archived"] and r["excluded"]] == ["a.fits"]


def test_incremental_reuse_changes_removal_and_regrouping(tree, monkeypatch):
    root, index, band = tree
    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "read_observation", lambda *a, **kw: pytest.fail("Reopened unchanged FITS"))
        (band / "flagged_obs.dat").write_text("b.fits")
        assert refresh(root, index)["reused"] == 2
    client = create_app(config=config(root, index)).test_client()
    client.get("/archive")
    assert open_request(client, KEY).status_code == 200
    assert client.get(dataset_url(client)).json["observations"][0]["filename"] == "a.fits"
    # In-place replacement with identical size and restored mtime still changes ctime.
    original = (band / "a.fits").stat()
    copyfile(SAMPLES[2], band / "a.fits")
    os.utime(band / "a.fits", ns=(original.st_atime_ns, original.st_mtime_ns))
    (band / "b.fits").unlink()
    stats = refresh(root, index)
    assert stats["scanned"] == stats["candidate_files"] == 1
    other = root / "23.1-1" / "m_band" / "nested"
    other.mkdir(parents=True)
    copyfile(SAMPLES[1], other / "other.fits")
    assert refresh(root, index)["review_files"] == 2
    assert "cepa" in document(index, "review")["multiple_locations"]
    assert "No enabled datasets" in client.get("/archive").text
    (other / "other.fits").unlink()
    assert refresh(root, index)["reused"] == 1
    assert "1 indexed observation" in client.get("/archive").text


def test_discovery_conflicts_and_allowlist(tree, tmp_path):
    root, index, band = tree
    x = band.parent / "x_band" / "nested"
    k = band.parent / "k_band" / "nested"
    x.mkdir(parents=True)
    k.mkdir(parents=True)
    amended(x, name="valid.fits", OBJECT="xcepa", MOLECULE="CH3OH 12178", FREQ=12178595000, RESTFRQ=12178595000)
    amended(x, name="wrong.fits")
    amended(k, name="unknown.fits", MOLECULE="UNKNOWN")
    amended(band, name="alias.fits", OBJECT="CepA")
    amended(band, name="wrong_123456.fits")
    amended(band, name="freq.fits", RESTFRQ=12)
    target = tmp_path / "external"
    target.mkdir()
    amended(target)
    (band / "link.fits").symlink_to(target / "changed.fits")
    (band / "sub").symlink_to(target)
    amended(root, name="outside.fits")
    stats = refresh(root, index)
    assert stats["candidate_files"] == 4 and stats["review_files"] == 4
    review = document(index, "review")
    issues = {Path(r["path"]).name: str(r["reasons"]) for r in review["files"]}
    assert "Band directory" in issues["wrong.fits"] and "K-band" in issues["unknown.fits"]
    assert "Filename label" in issues["wrong_123456.fits"] and "RESTFRQ" in issues["freq.fits"]
    assert {Path(r["path"]).name for r in review["skipped"]} == {"link.fits", "sub", "outside.fits"}
    assert review["multiple_labels"]
    client = create_app(config=config(root, index)).test_client()
    page = client.get("/archive").text
    for label, line in (("CepA", "CH3OH 6668"), ("xcepa", "CH3OH 12178")):
        key = dataset_id(label, line)
        assert key in document(index)["datasets"] and key not in page and label not in page
        assert open_request(client, key).status_code == 404
    assert client.post("/archive/refresh").status_code == 404
    assert open_request(client, KEY, csrf="bad").status_code == 403
    assert open_request(client, KEY, revision="stale").status_code == 409
    limited = create_app(config={**config(root, index), "FITS_MAX_FILES": 1}).test_client()
    limited.get("/archive")
    assert open_request(limited, KEY).status_code == 413


@pytest.mark.parametrize("failure", ["traversal", "publish"])
def test_failed_refresh_leaves_previous_index_and_workspace(tree, monkeypatch, failure):
    root, index, band = tree
    client = create_app(config=config(root, index)).test_client()
    client.get("/archive")
    assert open_request(client, KEY).status_code == 200
    old = dataset_url(client)
    before = index.read_bytes()
    copyfile(SAMPLES[2], band / "new.fits")

    def fail(*args, **kwargs):
        raise OSError("test failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "listdir" if failure == "traversal" else "replace", fail)
        with pytest.raises(OSError, match="test failure"):
            refresh(root, index)
    assert index.read_bytes() == before and dataset_url(client) == old
    assert "new.fits" not in client.get("/archive").text
    assert open_request(client, KEY, revision=old.rsplit("/", 1)[-1]).status_code == 200


@pytest.mark.parametrize("name", ["flagged_obs.dat", "a.fits", "b.fits"])
def test_changed_member_fails_without_losing_workspace(tree, name):
    root, index, band = tree
    client = create_app(config=config(root, index)).test_client()
    client.get("/archive")
    assert open_request(client, KEY).status_code == 200
    old = dataset_url(client)
    before = client.get(old).json
    file = band / name
    file.write_bytes(b"!" + file.read_bytes()[1:])
    response = open_request(client, KEY, revision=old.rsplit("/", 1)[-1])
    assert response.status_code == 409 and "SHA-256" in response.json["error"]["message"]
    assert dataset_url(client) == old and client.get(old).json == before


def test_open_takes_one_generation_during_concurrent_publish(tree, monkeypatch):
    root, index, band = tree
    client = create_app(config=config(root, index)).test_client()
    client.get("/archive")
    original = archive.ArchiveFile._open

    def publish_during_open(member):
        if member.filename == "flagged_obs.dat":
            copyfile(SAMPLES[2], band / "new.fits")
            refresh(root, index)
        return original(member)

    with monkeypatch.context() as patch:
        patch.setattr(archive.ArchiveFile, "_open", publish_during_open)
        assert open_request(client, KEY).status_code == 200
    old = dataset_url(client)
    assert len(client.get(old).json["observations"]) == 1
    assert "3 indexed observations" in client.get("/archive").text
    assert open_request(client, KEY, revision=old.rsplit("/", 1)[-1]).status_code == 200
    assert len(client.get(dataset_url(client)).json["observations"]) == 2


def test_root_binding_config_and_state_boundaries(tree, tmp_path):
    root, index, band = tree
    other = tmp_path / "different"
    other.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(root)
    original = index.read_bytes()
    for source, output in [(root, root / "index.zip"), (root, alias / "index.zip"), (alias, index), (other, index)]:
        with pytest.raises(archive.ArchiveConfigError):
            refresh(source, output)
    assert not (root / "index.zip").exists() and index.read_bytes() == original
    for changes in (dict(ARCHIVE_ENABLED=[]), dict(ARCHIVE_ENABLED=["bad"]), dict(ARCHIVE_ROOT=other),
                    dict(ARCHIVE_MANIFEST=index), dict(ARCHIVE_APPROVALS=index), dict(ARCHIVE_INDEX=None)):
        with pytest.raises(archive.ArchiveConfigError):
            create_app(config={**config(root, index), **changes})


def test_unreadable_file_is_reported_then_retried(tree, monkeypatch):
    root, index, band = tree
    copyfile(SAMPLES[2], band / "lost.fits")

    def denied(directory, name, stage, row):
        raise PermissionError(13, "access denied", name)

    with monkeypatch.context() as patch:
        patch.setattr(archive_pilot, "stage_file", denied)
        stats = refresh(root, index)
    assert stats["candidate_files"] == 2 and stats["review_files"] == 1
    rejected, = document(index, "review")["files"]
    assert rejected["path"].endswith("lost.fits") and "PermissionError" in rejected["reasons"][0]
    assert refresh(root, index)["candidate_files"] == 3


@pytest.mark.parametrize("problem", ["malformed", "competing", "link"])
def test_unsafe_flags_do_not_reset_dataset_to_unflagged(tree, problem):
    root, index, band = tree
    nested = band / "new"
    nested.mkdir()
    copyfile(SAMPLES[2], nested / "c.fits")
    flags = band / "flagged_obs.dat"
    if problem == "malformed":
        flags.write_bytes(b"a.fits\0")
    elif problem == "competing":
        (nested / flags.name).write_text("c.fits")
    else:
        flags.symlink_to(flags.rename(band / "other"))
    assert refresh(root, index)["withheld_datasets"] == 1
    assert document(index, "review")["flag_files"]
    client = create_app(config=config(root, index)).test_client()
    assert KEY not in client.get("/archive").text
    assert open_request(client, KEY).status_code == 404


def test_nested_local_sidecar_and_duplicate_basenames(tree):
    root, index, band = tree
    sub = band / "nested"
    sub.mkdir()
    for path in band.glob("*.*"):
        path.rename(sub / path.name)
    refresh(root, index)
    entry = document(index, "datasets/" + KEY)
    assert entry["flag_file"]["path"].endswith("nested/flagged_obs.dat")
    (sub / "flagged_obs.dat").rename(band / "flagged_obs.dat")
    copyfile(SAMPLES[-1], band / "a.fits")
    refresh(root, index)
    client = create_app(config=config(root, index)).test_client()
    client.get("/archive")
    assert open_request(client, KEY).status_code == 200
    flags = client.get(dataset_url(client) + "/archive-flags").json["observations"]
    assert [r["filename"] for r in flags if r["archived"]] == ["a.fits", "a.fits"]
