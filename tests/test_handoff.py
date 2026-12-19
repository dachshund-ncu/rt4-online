"""Both signed sessions and both revisions must still be current at publication."""

import re
from types import SimpleNamespace

import pytest

from rt4_simple_fits_viewer import create_app
from rt4_simple_fits_viewer.main import routes
from rt4_simple_fits_viewer.ssddr import review_routes
from rt4_simple_fits_viewer.ssddr.workspace import Workspace, transition
from test_archive import pilot
from test_ssddr_online import META
from test_viewer import SAMPLES


def credentials(client):
    csrf = re.search('data-csrf="([^"]+)"', client.get("/").text)[1]
    owner = re.search('data-csrf="([^"]+)"', client.get("/ssddr/").text)[1]
    return csrf, {"X-CSRF-Token": owner}


def viewer_url(client):
    return re.search('data-dataset-url="([^"]*)"', client.get("/viewer").text)[1]


@pytest.fixture
def ready(pilot, tmp_path, monkeypatch):
    reviews = review_routes.Reviews(tmp_path)
    monkeypatch.setattr(review_routes, "Reviews", lambda *args, **kwargs: reviews)
    app = create_app(initial_fits=[SAMPLES[1]], config={
        **pilot, "INTEGRATED": True, "SSDDR_CALIBRATION_REFRESH": False,
        "SSDDR_WORKSPACE_DIR": tmp_path / "work", "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "cache",
    })
    client = app.test_client()
    csrf, headers = credentials(client)
    previous = viewer_url(client)
    owner = headers["X-CSRF-Token"]
    staged = tmp_path / "staged"
    staged.mkdir()
    with reviews.upload(owner):
        key = reviews.publish(staged, owner, "raw.tar.bz2", "on-off", False)["id"]
    with reviews.current(owner, key) as entry:
        workspace = Workspace.create(META, (2, 3))
        workspace.automatic_calibration = False
        for pol in ("LHC", "RHC"):
            for action in ("accept", "summary", "confirm"):
                transition(workspace, dict(pol=pol, action=action, pair="prepared.0"))
        entry.update(workspace)
        entry.result.write_bytes(SAMPLES[0].read_bytes())
    base = f"/ssddr/review/{key}"
    result = client.post(base + "/export", headers=headers, json={"revision": entry.revision}).json
    form = dict(csrf=csrf, revision=previous.split("/")[-1], product=result["product"]["token"],
                reduction_revision=str(entry.revision))
    yield SimpleNamespace(app=app, client=client, headers=headers, entry=entry, form=form, url=base + "/viewer",
                          previous=previous, result=result, reviews=reviews)
    reviews.close()


def test_product_requires_both_signed_sessions_and_tokens(ready):
    p = ready
    other = p.app.test_client()
    other_csrf, other_headers = credentials(other)
    assert other.get(p.result["download"]).status_code == 404
    assert other.post(p.url, headers=p.headers, data=p.form).status_code == 403
    assert other.post(p.url, headers=other_headers, data={**p.form, "csrf": other_csrf, "revision": ""}).status_code == 404
    assert p.client.post(p.url, data=p.form).status_code == 403
    assert p.client.post(p.url, headers=p.headers, data={**p.form, "csrf": other_csrf}).status_code == 403
    assert p.client.post(p.url, headers=p.headers, json=p.form).status_code == 415
    for changes, expected in [
        ({"product": "wrong"}, 404), ({"revision": ""}, 409), ({"reduction_revision": "0"}, 409),
        ({"path": "/tmp/other.fits"}, 400), ({"product": ["a", "b"]}, 400),
    ]:
        assert p.client.post(p.url, headers=p.headers, data=p.form | changes).status_code == expected
    assert viewer_url(p.client) == p.previous
    assert p.client.post(p.url, headers=p.headers, data=p.form).json == {"opened": True}
    assert p.client.post(p.url, headers=p.headers, data=p.form).status_code == 409
    url = viewer_url(p.client)
    assert url != p.previous and other.get(url).status_code == 404
    assert p.client.get(p.result["download"]).data == SAMPLES[0].read_bytes()
    item, = p.client.get(url).json["observations"]
    assert item["filename"] == p.result["filename"]
    p.entry.download_deadline = 0
    assert p.client.get(p.result["download"]).status_code == 404
    with p.reviews.lock:
        p.reviews._remove(p.entry.identifier)
    assert p.client.get(url).json["observations"] == [item]


def test_failed_admission_keeps_workspace_and_current_download(ready):
    p = ready
    for limit in ("FITS_MAX_BYTES", "FITS_MAX_FILES", "FITS_MAX_SAMPLES"):
        p.app.config[limit] = 0
        assert p.client.post(p.url, headers=p.headers, data=p.form).status_code == 413
        p.app.config[limit] = None
    assert p.client.get(p.result["download"]).data == SAMPLES[0].read_bytes()
    p.entry.result.write_bytes(b"invalid FITS")
    assert p.client.post(p.url, headers=p.headers, data=p.form).status_code == 422
    assert p.client.get(p.result["download"]).data == b"invalid FITS"
    assert viewer_url(p.client) == p.previous


@pytest.mark.parametrize("change", ["expired", "removed", "unfinished", "revised", "replaced"])
def test_product_rechecked_after_decode(ready, change, monkeypatch):
    p = ready
    load = routes.load_dataset

    def interrupt(*args, **kwargs):
        dataset = load(*args, **kwargs)
        with p.reviews.lock:
            if change == "expired":
                p.entry.download_deadline = 0
            elif change == "removed":
                p.reviews._remove(p.entry.identifier)
            elif change == "unfinished":
                p.entry.metadata["completed"] = False
            elif change == "revised":
                p.entry.revision += 1
            else:
                p.entry.result.unlink()
                p.entry.result.write_bytes(SAMPLES[-1].read_bytes())
        return dataset

    monkeypatch.setattr(routes, "load_dataset", interrupt)
    assert p.client.post(p.url, headers=p.headers, data=p.form).status_code in (404, 409)
    assert viewer_url(p.client) == p.previous


def test_expired_reference_stays_revoked_after_download_renewal(ready, monkeypatch):
    p = ready
    p.entry.download_deadline = 0
    monkeypatch.setattr(routes, "load_dataset", lambda *a, **kw: pytest.fail("Decoded an expired product"))
    assert p.client.post(p.url, headers=p.headers, data=p.form).status_code == 404
    assert p.client.get(p.result["download"]).status_code == 404
    new = p.client.post(p.url.removesuffix("/viewer") + "/export", headers=p.headers,
                        json={"revision": p.entry.revision}).json
    assert new["product"]["token"] != p.form["product"]
    assert p.client.get(new["download"]).data == SAMPLES[0].read_bytes()
    assert p.client.post(p.url, headers=p.headers, data=p.form).status_code == 404
    assert viewer_url(p.client) == p.previous
