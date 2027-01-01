"""Desktop 2.20 filename matching, snapshot integrity and private overrides."""

from hashlib import sha256
import json
from shutil import copyfile

import pytest

from rt4_online import archive, create_app
from rt4_online.archive_pilot import run
from science_response import read_science
from test_archive import digest, entries, open_request
from test_viewer import SAMPLES, dataset_url, mutation


def approve(config, entry):
    config["ARCHIVE_APPROVALS"].write_text(json.dumps({
        "schema": "rt4-archive-approvals-v1",
        "approvals": [{"dataset_id": entry["dataset_id"], "entry_sha256": digest(entry)}],
    }))


def snapshot(tmp_path, raw=b"a.fits\n"):
    root = tmp_path / "input"
    band = root / "example" / "m_band"
    band.mkdir(parents=True)
    for name in ("a.fits", "b.fits", "c.fits"):
        copyfile(SAMPLES[0], band / name)
    sidecar = band / "flagged_obs.dat"
    sidecar.write_bytes(raw)
    output = tmp_path / "inventory"
    run(root, output)
    config = dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_MANIFEST=output / "manifest.json",
                  ARCHIVE_APPROVALS=tmp_path / "approvals.json")
    entry, = entries(config)
    assert entry["flag_file"] == {"path": "example/m_band/flagged_obs.dat",
                                 "size_bytes": len(raw), "sha256": sha256(raw).hexdigest()}
    approve(config, entry)
    return config, entry["dataset_id"], sidecar


def opened(app, key):
    client = app.test_client()
    client.get("/")
    assert open_request(client, key).status_code == 200
    return client


def test_desktop_basename_matches_every_occurrence_at_identical_times(tmp_path):
    raw = b"/some/tie.fits\r\ntie.fits\n\nOTHER.fits\nghost\n59813.19805555556\n spaced .fits\n"
    config, key, sidecar = snapshot(tmp_path, raw)
    # Explicit, operator-reviewed order for the cross-directory Desktop fixture.
    doc = json.loads(config["ARCHIVE_MANIFEST"].read_text())
    entry, = doc["datasets"]
    rows = entry["observations"]
    rows.append(rows[0].copy())
    entry["observation_count"] = 4
    for row, name in zip(rows, ["a/tie.fits", "b/tie.fits", "a/other.fits", "a/spaced .fits"], strict=True):
        path = sidecar.parent / name
        path.parent.mkdir(exist_ok=True)
        copyfile(SAMPLES[0], path)
        row["path"] = path.relative_to(config["ARCHIVE_ROOT"]).as_posix()
    sidecar.rename(sidecar.parent / "a" / sidecar.name)
    entry["flag_file"]["path"] = "example/m_band/a/flagged_obs.dat"
    config["ARCHIVE_MANIFEST"].write_text(json.dumps(doc))
    approve(config, entry)
    client = opened(create_app(config=config), key)
    url = dataset_url(client)
    flags = client.get(url + "/archive-flags").json
    assert flags["unmatched"] == 4
    obs = flags["observations"]
    assert len({o["mjd"] for o in obs}) == 1
    assert [o["archived"] for o in obs] == [True, True, False, False]
    assert [o["filename"] for o in client.get(url).json["observations"]] == ["other.fits", "spaced .fits"]
    assert mutation(client, url + "/archive-flags", excluded=[obs[0]["id"]]).status_code == 200
    assert [o["id"] for o in client.get(dataset_url(client)).json["observations"]] == [o["id"] for o in obs[1:]]


def check_science(client, ids):
    data = client.get(dataset_url(client)).json
    assert [o["id"] for o in data["observations"]] == ids
    span = dict(first=ids[0], last=ids[-1])
    for key, query in [
        ("dynamic_url", dict(layout="native")), ("light_curve_url", dict(layout="native", velocity=0)),
        ("diagnostics_url", span), ("average_url", span), ("integration_url", dict(span, lower=1205, upper=1252)),
    ]:
        packet = read_science(client, data[key], query_string=query)
        assert packet["observation_ids"] == ids
    with client.post(data["export_urls"]["integrated"], json=dict(
            selection=[dict(span, lower=1205, upper=1252)], format="csv", separator=";", include_iso=True)) as result:
        assert result.status_code == 200
        assert len(result.data.splitlines()) == len(ids) + 1


def test_flags_are_private_revision_scoped_and_reset_on_reopen(tmp_path):
    config, key, _ = snapshot(tmp_path)
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]
    app = create_app(config=config)
    first, second = opened(app, key), opened(app, key)
    url = dataset_url(first)
    flags_url = url + "/archive-flags"
    rows = first.get(flags_url).json["observations"]
    a, b, c = [o["id"] for o in rows]
    check_science(first, [b, c])
    assert second.get(flags_url).status_code == 404
    assert mutation(second, flags_url, excluded=[b]).status_code == 404
    assert mutation(first, flags_url, csrf="bad").status_code == 403
    assert mutation(first, flags_url, revision="stale").status_code == 409
    assert mutation(first, flags_url, excluded=["bad"]).status_code == 422
    assert mutation(first, flags_url, excluded=[a, b, c]).status_code == 422
    assert dataset_url(first) == url
    assert mutation(first, flags_url, excluded=[b]).status_code == 200
    assert first.get(url).status_code == 404 and mutation(first, flags_url).status_code == 404
    updated = dataset_url(first)
    assert [(o["archived"], o["excluded"]) for o in first.get(updated + "/archive-flags").json["observations"]] == [
        (True, False), (False, True), (False, False)]
    check_science(first, [a, c])
    assert mutation(first, updated + "/archive-flags").status_code == 200
    check_science(first, [a, b, c])
    assert open_request(first, key, revision=dataset_url(first).split("/")[-1]).status_code == 200
    for client in (first, second):
        assert [o["filename"] for o in client.get(dataset_url(client)).json["observations"]] == ["b.fits", "c.fits"]
    assert before == [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]


@pytest.mark.parametrize("change", ["missing", "same_size", "size", "link"])
def test_failed_sidecar_verification_keeps_live_workspace(tmp_path, change):
    config, key, sidecar = snapshot(tmp_path)
    client = opened(create_app(config=config), key)
    url = dataset_url(client)
    before = client.get(url).json
    if change == "missing":
        sidecar.unlink()
    elif change == "link":
        sidecar.symlink_to(sidecar.rename(tmp_path / "external"))
    else:
        sidecar.write_bytes(b"b.fits\n" if change == "same_size" else b"")
    response = open_request(client, key, revision=before["revision"])
    assert response.status_code == 409
    assert "flagged_obs.dat" in response.json["error"]["message"] and str(tmp_path) not in response.text
    assert dataset_url(client) == url and client.get(url).json == before


@pytest.mark.parametrize("raw,code", [
    (b"a.fits\nwrong\0name", "invalid_flags"), (b"a.fits\r\r\n", "invalid_flags"),
    (b"\xff", "invalid_flags"), (b"a.fits\nb.fits\nc.fits", "all_excluded"),
    (b"x" * (1024 * 1024 + 1), "flag_too_large"),
])
def test_unusable_pinned_flags_are_reported_and_cannot_replace(tmp_path, raw, code):
    config, key, _ = snapshot(tmp_path, raw)
    assert json.loads((tmp_path / "inventory/review.json").read_text())["flag_files"]
    client = create_app(SAMPLES, config).test_client()
    url = dataset_url(client)
    assert client.get(url + "/archive-flags").status_code == 404
    response = open_request(client, key, revision=url.split("/")[-1])
    assert response.json["error"]["code"] == code
    assert dataset_url(client) == url


def test_sidecar_only_change_needs_a_new_approval(tmp_path):
    config, key, sidecar = snapshot(tmp_path, b"")
    original, = entries(config)
    client = opened(create_app(config=config), key)
    assert len(client.get(dataset_url(client)).json["observations"]) == 3
    sidecar.write_bytes(b"b.fits")
    run(config["ARCHIVE_ROOT"], tmp_path / "new")
    config["ARCHIVE_MANIFEST"] = tmp_path / "new/manifest.json"
    changed, = entries(config)
    assert original | {"flag_file": changed["flag_file"]} == changed
    with pytest.raises(archive.ArchiveConfigError, match="Snapshot mismatch"):
        create_app(config=config)
    approve(config, changed)
    client = opened(create_app(config=config), key)
    assert [o["filename"] for o in client.get(dataset_url(client)).json["observations"]] == ["a.fits", "c.fits"]


@pytest.mark.parametrize("path", ["/flagged_obs.dat", "../flagged_obs.dat", "example/x_band/flagged_obs.dat"])
def test_pinned_flag_path_must_be_local(tmp_path, path):
    config, _, _ = snapshot(tmp_path)
    doc = json.loads(config["ARCHIVE_MANIFEST"].read_text())
    entry, = doc["datasets"]
    entry["flag_file"]["path"] = path
    config["ARCHIVE_MANIFEST"].write_text(json.dumps(doc))
    approve(config, entry)
    with pytest.raises(archive.ArchiveConfigError, match="flagged_obs.dat"):
        create_app(config=config)


def test_sidecar_is_read_once_on_open_and_matches_literal_posix_name(tmp_path, monkeypatch):
    config, key, sidecar = snapshot(tmp_path, b"a:1.fits\n")
    (sidecar.parent / "a.fits").rename(sidecar.parent / "a:1.fits")
    run(config["ARCHIVE_ROOT"], tmp_path / "renamed")
    config["ARCHIVE_MANIFEST"] = tmp_path / "renamed/manifest.json"
    approve(config, entries(config)[0])
    reads = []
    original = archive.ArchiveFile._open

    def track(member):
        if member.filename == sidecar.name:
            reads.append(member.filename)
        return original(member)

    monkeypatch.setattr(archive.ArchiveFile, "_open", track)
    client = create_app(config=config).test_client()
    client.get("/")
    assert "3 manifest observations" in client.get("/archive").text
    assert not reads
    assert open_request(client, key).status_code == 200
    url = dataset_url(client)
    flags = client.get(url + "/archive-flags").json
    assert [r["filename"] for r in flags["observations"] if r["excluded"]] == ["a:1.fits"]
    assert mutation(client, url + "/archive-flags").status_code == 200
    assert reads == [sidecar.name]


def test_flagged_members_are_still_verified_and_count_towards_limits(tmp_path):
    config, key, sidecar = snapshot(tmp_path)
    limited = create_app(config={**config, "FITS_MAX_FILES": 2}).test_client()
    limited.get("/")
    assert open_request(limited, key).status_code == 413
    client = create_app(config=config).test_client()
    client.get("/")
    (sidecar.parent / "a.fits").unlink()
    assert open_request(client, key).status_code == 409
    assert dataset_url(client) == ""


def test_pinned_flag_count_is_explicit_and_session_checked(tmp_path):
    config, key, sidecar = snapshot(tmp_path)
    client = create_app(config=config).test_client()
    client.get("/archive")
    with client.session_transaction() as state:
        form = dict(csrf=state["csrf"], dataset_id=key, revision="")
    url = "/archive/flag-counts"
    assert client.post(url, data=form | {"csrf": ""}).status_code == 403
    assert client.post(url, data=form | {"dataset_id": "unapproved"}).status_code == 404
    assert client.post(url, data=form).json == {"counts": {key: 1}}
    sidecar.write_bytes(b"b.fits\n")
    assert client.post(url, data=form).status_code == 409
