"""Cross-application SSDDR snapshot checks on private, disposable archive trees."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Event
from types import SimpleNamespace

import pytest

from rt4_online import archive_staging
from rt4_online.ssddr import review_routes
from test_archive_import import Client
from test_archive_live import tree
from test_archive_write import pilot_app
from test_handoff import another_product, credentials, selection
from test_ssddr_online import META
from test_viewer import SAMPLES

URL = "/ssddr/review/archive"


@pytest.fixture
def pair(tree, tmp_path, monkeypatch, request):
    reviews = review_routes.Reviews(tmp_path)
    monkeypatch.setattr(review_routes, "Reviews", lambda *args, **kwargs: reviews)
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=getattr(request, "param", False))
    client = app.test_client()
    csrf, headers = credentials(client)
    owner = headers["X-CSRF-Token"]
    folder = tmp_path / "staged"
    folder.mkdir()
    with reviews.upload(owner):
        key = reviews.publish(folder, owner, "raw.tar.bz2", "frequency-switch", False)["id"]
    with reviews.current(owner, key) as entry:
        workspace = review_routes.Workspace.create(dict(META, observing_mode="frequency-switch"), (2, 3))
        workspace.metadata.update(source="cepa", mjd=57800.)
        workspace.automatic_calibration = False
        for pol in ("LHC", "RHC"):
            for action in ("accept", "summary", "confirm"):
                review_routes.transition(workspace, dict(pol=pol, action=action, pair="prepared.0"))
        entry.update(workspace)
        entry.result.write_bytes(SAMPLES[2].read_bytes())
        entry.download_token(900)
    yield SimpleNamespace(app=app, client=client, headers=headers, entry=entry, reviews=reviews,
                          form=dict(csrf=csrf, revision=""), service=app.extensions["imports"])
    reviews.close()
    app.extensions["imports"].close()


def transfer(p, **changes):
    data = dict(csrf=p.form["csrf"], action="new", generation="", selection=selection(p)["selection"])
    return p.client.post(URL, headers=p.headers, data=data | changes)


def review(p, identifier):
    user = Client(p.app, p.client)
    assert user.url == "/archive/imports/" + identifier
    return user


def test_snapshot_equivalent_to_upload_survives_removal(pair, tree, tmp_path):
    p = pair
    path = f"/ssddr/review/{p.entry.identifier}/fits/{p.entry.download}"
    response = p.client.get(path)
    name = response.headers["Content-Disposition"].split("filename=")[1]
    direct = tmp_path / name
    direct.write_bytes(response.data)
    ordinary = Client(p.app)
    ordinary.add(direct)
    expected, = ordinary.review()
    result = transfer(p)
    assert result.status_code == 200 and result.json["staged"] == 1
    user = review(p, result.json["batch"])
    with p.reviews.lock:
        p.reviews._remove(p.entry.identifier)
    assert p.client.get(path).status_code == 404
    row, = user.review()
    assert row["path"] == name and row["sha256"] == sha256(response.data).hexdigest()
    for key in ("header", "status", "reasons", "sha256", "spectral_sha256", "destination", "intensity_unit"):
        assert expected[key] == row[key]
    target = tree[2] / name
    assert row["status"] == "Ready" and not target.exists()
    assert user.confirm(row["id"]).status_code == 200
    assert target.read_bytes() == response.data


def test_session_ownership_and_reference_contract(pair, tree):
    p = pair
    refs = selection(p)["selection"]
    form = dict(csrf=p.form["csrf"], action="new", generation="", selection=refs)
    other = p.app.test_client()
    csrf, headers = credentials(other)
    assert other.post(URL, headers=headers, data=form | dict(csrf=csrf)).status_code == 404
    assert other.post(URL, headers=p.headers, data=form).status_code == 403
    assert p.client.post(URL, data=form).status_code == 403
    assert p.client.post(URL, headers=p.headers | {"Origin": "https://invalid.example"}, data=form).status_code == 403
    assert p.client.post(URL, headers=p.headers, json=form).status_code == 415
    for changes, expected in [
        (dict(csrf=csrf), 403), (dict(path="/tmp/result.fits"), 400), (dict(selection=refs * 2), 400),
        (dict(selection=refs[0][:-48] + "0" * 48), 404),
        (dict(action="replace"), 400), (dict(selection="bad"), 400),
        (dict(selection=refs[0].replace(":1:", ":0:")), 409),
    ]:
        assert transfer(p, **changes).status_code == expected
    p.entry.download_deadline = 0
    assert transfer(p, selection=refs).status_code == 404
    assert not p.service.batches
    app = pilot_app(tree)
    client = app.test_client()
    _, headers = credentials(client)
    assert "archive-selected" not in client.get("/ssddr/").text
    assert client.post(URL, headers=headers, data=form).status_code == 403


def test_pending_append_replace_cancel_and_limits(pair, tree, tmp_path):
    p = pair
    user = review(p, transfer(p).json["batch"])
    before, = user.review()
    pending = transfer(p).json
    assert pending["observations"] == 1
    p.service.max_files = 1
    assert transfer(p, action="append", generation=pending["pending"]).status_code == 413
    assert user.review()[0]["id"] == before["id"]
    p.service.max_files = 2
    flag = tmp_path / "flagged_obs.dat"
    flag.write_bytes(b"other.fits\n")
    user.add(flag)
    assert transfer(p, action="replace", generation=pending["pending"]).status_code == 409
    assert user.review()[0]["status"] == "Ready"
    pending = transfer(p).json
    assert pending["lists"] == 1
    assert transfer(p, action="append", generation=pending["pending"]).json["staged"] == 1
    assert user.confirm(before["id"]).status_code == 409
    assert [r["status"] for r in user.review()] == ["Duplicate", "Duplicate"]
    pending = transfer(p).json
    replacement = transfer(p, action="replace", generation=pending["pending"]).json["batch"]
    assert user.remove().status_code == 404
    assert len(review(p, replacement).review()) == 1
    assert review(p, replacement).remove().status_code == 204
    assert p.entry.downloadable(p.entry.download) and len(selection(p)["selection"]) == 1


@pytest.mark.parametrize("change", ["reset", "expired", "revised", "replaced", "removed"])
@pytest.mark.parametrize("action", ["append", "replace"])
def test_concurrent_change_rolls_back_whole_transfer(pair, monkeypatch, change, action):
    p = pair
    user = review(p, transfer(p).json["batch"])
    old = user.review()
    second = another_product(p, sample=3)
    pending = transfer(p).json["pending"]
    copying, resume = Event(), Event()
    validate = archive_staging.validate

    def pause(*args):
        row = validate(*args)
        if row[0]["sha256"] == sha256(second.result.read_bytes()).hexdigest():
            copying.set()
            assert resume.wait(10)
        return row

    monkeypatch.setattr(archive_staging, "validate", pause)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(transfer, p, action=action, generation=pending)
        assert copying.wait(10)
        try:
            with p.reviews.lock:
                if change == "expired":
                    p.entry.download_deadline = 0
                elif change == "reset":
                    p.entry.revoke_product()
                elif change == "revised":
                    p.entry.revision += 1
                elif change == "replaced":
                    p.entry.result.write_bytes(SAMPLES[0].read_bytes())
                else:
                    p.reviews._remove(p.entry.identifier)
        finally:
            resume.set()
        assert future.result().status_code in (404, 409)
    assert user.review() == old
    assert len(list(p.service.root.glob("batch-*/*"))) == 1
    assert next(iter(p.service.batches.values())).reserved == old[0]["size_bytes"]


def test_units_calibration_and_unknown_source_metadata(pair):
    p = pair
    second = another_product(p, sample=3, unit="Jy", OBJECT="new")
    second.metadata.update(calibrated=True, calibration_warnings={
        "LHC": dict(coverage=[56400, 56401], observation_mjd=57000, endpoint_mjd=56401)})
    user = review(p, transfer(p).json["batch"])
    first, last = user.review()
    assert first["calibration"] == "Uncalibrated"
    assert last["calibration"] == "Calibrated" and last["intensity_unit"] == "Jy"
    assert last["calibration_warnings"] == second.metadata["calibration_warnings"]


def test_read_only_and_foreign_review(pair, tree):
    p = pair
    identifier = transfer(p).json["batch"]
    other = p.app.test_client()
    csrf, _ = credentials(other)
    response = other.get("/archive/imports/" + identifier, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 404
    mode = tree[0].stat().st_mode
    try:
        tree[0].chmod(0o500)
        assert "archive-product" not in p.client.get("/ssddr/").text
        assert transfer(p).status_code == 403
    finally:
        tree[0].chmod(mode)


def test_failed_copy_preserves_pending_revision(pair, monkeypatch):
    p = pair
    original = review(p, transfer(p).json["batch"])
    row, = original.review()
    previous = transfer(p).json["pending"]

    def fail(*args):
        raise OSError("no space")

    monkeypatch.setattr(archive_staging, "validate", fail)
    assert transfer(p, action="replace", generation=previous).status_code == 503
    assert original.confirm(row["id"]).status_code == 200
    assert p.entry.downloadable(p.entry.download)


@pytest.mark.parametrize("pair", [True], indirect=True)
def test_handoff_replacement(pair, tree):
    original = tree[2] / "a.fits"
    revised = another_product(pair, CALIB=47)
    # Both synthetic products deliberately have the same download basename.
    result = transfer(pair, selection=[item for item in selection(pair)["selection"]
                                       if item.startswith(revised.identifier + ":")])
    assert result.status_code == 200
    user = review(pair, result.json["batch"])
    rows = user.review()
    row, = [r for r in rows if r["status"] == "Replacement available"]
    assert row["flagged"] and row["renamed"]
    assert user.confirm(row["id"], confirm="replace").status_code == 200
    assert sha256(original.read_bytes()).hexdigest() == row["sha256"]
    saved, = tree[1].parent.glob("index.zip.versions/*/*.fits")
    assert saved.read_bytes() == SAMPLES[0].read_bytes()


def test_rotated_view_returns_and_imports_original_product(pair, tree):
    from test_handoff import BULK, viewer_url
    from test_rotation import operate

    p = pair
    original = p.entry.result.read_bytes()
    other = another_product(p, sample=0)
    assert p.client.post(BULK, headers=p.headers, data=selection(p)).status_code == 200
    url = viewer_url(p.client)
    rows = p.client.get(url).json["observations"]
    assert rows[0]["mjd"] < rows[1]["mjd"]
    changed = operate(p.client, url, "rotate", 1, channels=7, pol="both").json["dataset_url"]
    assert changed != url
    for row, entry in zip(rows, [other, p.entry], strict=True):
        result = p.client.post("/ssddr/review/source", headers=p.headers, data=dict(
            csrf=p.form["csrf"], revision=changed.split("/")[-1], observation=row["id"]))
        assert result.json["state"]["id"] == entry.identifier
    assert not p.service.batches
    data = result.json
    ref = f'{data["state"]["id"]}:{data["state"]["revision"]}:{data["product"]["token"]}'
    user = review(p, transfer(p, selection=[ref]).json["batch"])
    item, = user.review()
    assert item["sha256"] == sha256(original).hexdigest()
    assert user.confirm(item["id"]).status_code == 200
    assert (tree[2] / item["path"]).read_bytes() == original == p.entry.result.read_bytes()


@pytest.mark.parametrize("pair", [True], indirect=True)
@pytest.mark.parametrize("replace", [False, True])
def test_changed_product_requires_new_review(pair, tree, replace):
    p = pair
    entry = another_product(p, CALIB=47) if replace else p.entry
    original = entry.result.read_bytes()
    refs = [ref for ref in selection(p)["selection"] if ref.startswith(entry.identifier + ":")]
    user = review(p, transfer(p, selection=refs).json["batch"])
    item, = user.review()
    key = item["id"]
    operation = "replace" if replace else "import"
    before = {path: path.read_bytes() for path in tree[2].iterdir()}
    entry.revision += 1
    assert user.confirm(key, confirm=operation).json["code"] == "product_changed"
    assert user.confirm(key, confirm=operation).status_code == 409
    assert {path: path.read_bytes() for path in tree[2].iterdir()} == before
    revised = user.client.get(user.url, headers=user.headers).json
    assert revised["snapshot_only"] == [key] and revised["revision"] != user.revision
    user.revision = revised["revision"]
    assert user.confirm(key, confirm=operation).status_code == 200
    assert (tree[0] / item["destination"]).read_bytes() == original
    assert user.confirm(key, confirm=operation).status_code in (404, 409)
    assert (tree[2] / "flagged_obs.dat").read_bytes() == before[tree[2] / "flagged_obs.dat"]
