"""Incremental, read-only live archive checks against disposable trees."""

import json
import os
from pathlib import Path
from shutil import copyfile
import sys
from zipfile import ZipFile

import pytest

from rt4_online import archive, archive_live, archive_pilot, cli, create_app
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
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
    assert stats["candidate_files"] == 5 and stats["review_files"] == 3
    review = document(index, "review")
    issues = {Path(r["path"]).name: str(r["reasons"]) for r in review["files"]}
    assert "Incorrect archive subdirectory" in issues["wrong.fits"] and "Expected m_band" in issues["unknown.fits"]
    assert "wrong_123456.fits" not in issues and "RESTFRQ" in issues["freq.fits"]
    members = document(index, "datasets/" + KEY)["observations"]
    assert next(r for r in members if r["path"].endswith("wrong_123456.fits"))["warnings"] == [
        "Filename label disagrees with OBJECT"]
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
@pytest.mark.parametrize("enable_all", [False, True])
def test_changed_member_fails_without_losing_workspace(tree, name, enable_all):
    root, index, band = tree
    options = config(root, index, enabled=None if enable_all else (KEY,))
    client = create_app(config=options | {"ARCHIVE_ENABLE_ALL": enable_all}).test_client()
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


def test_enable_all_follows_refresh_without_replacing_workspace(tree, monkeypatch):
    root, index, band = tree
    app = create_app(config=dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True))
    client = app.test_client()
    assert KEY in client.get("/archive").text
    assert open_request(client, KEY).status_code == 200
    old = dataset_url(client)
    assert [r["filename"] for r in client.get(old).json["observations"]] == ["b.fits"]
    assert mutation(client, old + "/archive-flags").status_code == 200
    old = dataset_url(client)
    revision = old.rsplit("/", 1)[-1]
    before = client.get(old).json
    assert len(before["observations"]) == 2

    for member in band.glob("*.fits"):
        member.unlink()
    new_key = dataset_id("Alpha", "CH3OH 6668")
    amended(band, name="new.fits", OBJECT="Alpha")
    amended(band, name="conflict.fits", OBJECT="Alpha", RESTFRQ=12)
    amended(band, name="rejected.fits", OBJECT="Rejected", RESTFRQ=12)
    rejected = dataset_id("Rejected", "CH3OH 6668")
    assert refresh(root, index)["review_files"] == 2
    with monkeypatch.context() as patch:
        patch.setattr(archive.ArchiveFile, "_open", lambda member: pytest.fail(member.filename))
        page = client.get("/archive").text
        assert new_key in page and "new.fits" in page and "conflict.fits" not in page
        for key in (KEY, rejected):
            assert key not in page and open_request(client, key, revision=revision).status_code == 404
        assert dataset_url(client) == old and client.get(old).json == before

    assert open_request(client, new_key, revision=revision).status_code == 200
    current = dataset_url(client)
    rows = client.get(current).json["observations"]
    assert [row["filename"] for row in rows] == ["new.fits"]
    (band / "flagged_obs.dat").write_bytes(b"bad\0")
    assert refresh(root, index)["withheld_datasets"] == 1
    response = open_request(client, new_key, revision=current.rsplit("/", 1)[-1])
    assert response.status_code == 404
    page = client.get("/archive").text
    assert new_key not in page and "No enabled datasets" in page
    assert dataset_url(client) == current and client.get(current).json["observations"] == rows


def test_enable_all_config_is_explicit_and_exclusive(tree):
    root, index, _ = tree
    assert create_app().config["ARCHIVE_ENABLE_ALL"] is False
    options = dict(ARCHIVE_ROOT=root, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True)
    for changes in (dict(ARCHIVE_ROOT=None), dict(ARCHIVE_INDEX=None), dict(ARCHIVE_ENABLED=[KEY]),
                    dict(ARCHIVE_MANIFEST=index), dict(ARCHIVE_APPROVALS=index), dict(ARCHIVE_ENABLE_ALL=False)):
        with pytest.raises(archive.ArchiveConfigError, match="archive-|ARCHIVE_ENABLED"):
            create_app(config=options | changes)
    for value in ("false", "true", 1, None):
        with pytest.raises(archive.ArchiveConfigError, match="boolean"):
            create_app(config=options | dict(ARCHIVE_ENABLE_ALL=value))
    limited = create_app(config=options | dict(FITS_MAX_FILES=1)).test_client()
    limited.get("/archive")
    assert open_request(limited, KEY).status_code == 413


def test_enable_all_cli_and_explicit_order(tree, monkeypatch, capsys):
    root, index, band = tree
    amended(band, name="first.fits", OBJECT="Alpha")
    refresh(root, index)
    alpha = dataset_id("Alpha", "CH3OH 6668")
    base = ["rt4fv", "--no-browser", "--archive-root", str(root), "--archive-index", str(index)]
    apps = []
    monkeypatch.setattr(cli, "serve", lambda app, **kwargs: apps.append(app))
    for selection, expected in [(["--archive-enable-all"], [alpha, KEY]),
                                (["--archive-enable", KEY, "--archive-enable", alpha], [KEY, alpha])]:
        monkeypatch.setattr(sys, "argv", base + selection)
        cli.main()
        page = apps.pop().test_client().get("/archive").text
        assert page.index(expected[0]) < page.index(expected[1])

    for args, message in [
        (["rt4fv", "--no-browser", "--archive-enable-all"], "--archive-root"),
        (base + ["--archive-enable-all", "--archive-enable", KEY], "--archive-enable"),
        (base + ["--archive-enable-all", "--archive-manifest", str(index)], "--archive-manifest"),
        (base + ["--archive-enable-all", "--archive-approvals", str(index)], "--archive-approvals"),
    ]:
        monkeypatch.setattr(sys, "argv", args)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2 and message in capsys.readouterr().err.split("error:")[-1]
    assert not apps


def test_no_change_delta_and_external_flags(tree):
    root, index, band = tree
    app = create_app(config=config(root, index))
    live = app.extensions["archive"]
    before = live.snapshot()
    original = index.stat()
    stats = refresh(root, index)
    assert not stats["published"] and stats["publication_seconds"] == 0 and stats["reused"] == 2
    assert live.snapshot() is before and os.path.samestat(index.stat(), original)
    flags = band / "flagged_obs.dat"
    flags.unlink()
    assert refresh(root, index)["flag_changes"]["removed"] == 1
    assert live.snapshot()[0][KEY].flag_file is None
    for name, kind in [("a.fits", "added"), ("b.fits", "modified")]:
        flags.write_text(name)
        stats = refresh(root, index)
        assert stats["flag_changes"][kind] == 1 and stats["published"] and stats["scanned"] == 0
    (band / "b.fits").rename(band / "moved.fits")
    copyfile(SAMPLES[2], band / "a.fits")
    stats = refresh(root, index)
    assert stats["added"] == stats["removed"] == stats["modified"] == 1
    assert stats["scanned"] == 2


def test_incomplete_and_changing_inputs(tree, monkeypatch):
    root, index, band = tree
    path = band / "incoming.fits"
    payload = SAMPLES[2].read_bytes()
    path.write_bytes(payload[:-1])  # Missing FITS padding alone can escape a data-only read.
    assert refresh(root, index)["candidate_files"] == 2
    stats = refresh(root, index)
    assert stats["scanned"] == 1 and not stats["published"]
    path.write_bytes(payload)
    previous = index.read_bytes()
    original = archive_live.read_observation

    def writing(*args, **kwargs):
        row = original(*args, **kwargs)
        path.write_bytes(payload)
        return row

    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "read_observation", writing)
        with pytest.raises(ValueError, match="changed"):
            refresh(root, index)
    assert index.read_bytes() == previous
    assert refresh(root, index)["candidate_files"] == 3


def test_unavailable_and_empty_root(tree):
    root, index, band = tree
    previous = index.read_bytes()
    offline = root.rename(root.with_name("offline"))
    with pytest.raises(FileNotFoundError):
        refresh(root, index)
    root.mkdir()
    with pytest.raises(ValueError, match="empty"):
        refresh(root, index)
    assert index.read_bytes() == previous
    offline.rename(root)
    assert not refresh(root, index)["published"]


def test_unreadable_tree_cannot_displace_good_catalogue(tree):
    root, index, band = tree
    before = index.read_bytes()
    for path in band.glob("*.fits"):
        path.write_bytes(b"partial")
    with pytest.raises(ValueError, match="No readable FITS"):
        refresh(root, index)
    assert index.read_bytes() == before


def test_transfer_during_staging_is_deferred(tree, monkeypatch):
    root, index, band = tree
    before = index.read_bytes()
    copyfile(SAMPLES[2], band / "new.fits")
    publish = archive_live.publish

    def change(*args):
        publish(*args)
        (band / "flagged_obs.dat").write_text("b.fits")

    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "publish", change)
        with pytest.raises(ValueError, match="changed"):
            refresh(root, index)
    assert index.read_bytes() == before
    assert refresh(root, index)["published"]


def test_axis_upgrade_rebuilds_spectral_digests_even_for_identical_files(tree):
    root, index, _ = tree
    with ZipFile(index) as original:
        members = {key: original.read(key) for key in original.namelist()}
    info = json.loads(members["index.json"])
    assert info.pop("spectral_policy") == "rt4-full-band-v2"
    members["index.json"] = json.dumps(info)
    with ZipFile(index, "w") as old:
        for name, value in members.items():
            old.writestr(name, value)
    with ZipFile(index) as old, pytest.raises(archive.ArchiveConfigError, match="rt4-archive-refresh"):
        archive_live.metadata(old, root)
    assert refresh(root, index)["scanned"] == 2
    assert refresh(root, index)["reused"] == 2

def test_reload_binds_validated_entries_to_exact_bytes_and_summary(tree):
    root, index, band = tree
    live = archive_live.LiveArchive(root, index, None, enable_all=True)
    (first, _), v1 = live.snapshot(versioned=True)
    # A new generation with an unrelated group may share the old immutable value.
    amended(band, "other.fits", OBJECT="Other")
    refresh(root, index)
    (second, _), v2 = live.snapshot(versioned=True)
    assert v1 != v2 and second[KEY] is first[KEY] and len(second) == 2

    def rewrite(transform):
        temp = index.with_suffix(".new")
        with ZipFile(index) as old, ZipFile(temp, "w") as new:
            for name in old.namelist():
                new.writestr(name, transform(name, old.read(name)))
        os.replace(temp, index)

    def summary(name, raw):
        if name != "index.json":
            return raw
        info = json.loads(raw)
        info["datasets"][KEY]["excluded_count"] = 0
        return json.dumps(info)

    rewrite(summary)
    (third, _), v3 = live.snapshot(versioned=True)
    assert third[KEY] is not first[KEY] and third[KEY].excluded_count == 0

    def damage(name, raw):
        if name == "index.json":
            info = json.loads(raw)
            info.update(flag_parent=v3, changed_band="unrelated")
            return json.dumps(info)
        if name == f"datasets/{KEY}.json":
            entry = json.loads(raw)
            entry["observations"][0]["path"] = "../outside"
            return json.dumps(entry)
        return raw

    rewrite(damage)
    count = len(os.listdir("/proc/self/fd"))
    for _ in range(5):
        with pytest.raises(archive.ArchiveConfigError):
            live.snapshot()
        assert live.version == v3 and live.current[0] is third
    assert len(os.listdir("/proc/self/fd")) == count


def test_reviewed_catalogue_generation_binds_both_actions(tree):
    import re

    root, index, band = tree
    client = create_app(config=config(root, index)).test_client()
    page = client.get("/archive").text
    stamp = re.search('data-catalogue="([0-9a-f]{64})"', page)[1]
    with client.session_transaction() as state:
        form = dict(csrf=state["csrf"], dataset_id=KEY)
    headers = {"X-Archive-Catalogue": stamp}
    listing = "/archive/download/list"
    assert len(client.post(listing, data=form, headers=headers).json["observations"]) == 2
    copyfile(SAMPLES[2], band / "c.fits")
    refresh(root, index)
    for endpoint in [listing, "/archive/open"]:
        result = client.post(endpoint, data=form, headers=headers)
        assert result.status_code == 409 and result.json["error"]["code"] == "archive_changed"
    assert open_request(client, KEY).status_code == 200
    assert len(client.get(dataset_url(client)).json["observations"]) == 2
