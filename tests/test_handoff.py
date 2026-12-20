"""Both signed sessions and both revisions must still be current at publication."""

import re
from types import SimpleNamespace

from astropy.io import fits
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
    assert not p.client.get(url + "/session-flags").json["writable"]
    assert p.client.post(url + "/archive-flags/apply", data={
        "csrf": p.form["csrf"], "revision": url.split("/")[-1], "confirm": "apply",
    }).status_code == 403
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


PRODUCTS = "/ssddr/review/products"
BULK = "/ssddr/review/viewer"


def another_product(p, *, sample=0, unit=None, **cards):
    owner = p.entry.owner
    staged = p.entry.path.parent / "staged"
    staged.mkdir()
    with p.reviews.upload(owner):
        key = p.reviews.publish(staged, owner, "second.tar.bz2", "on-off", False)["id"]
    with p.reviews.current(owner, key) as entry:
        entry.update(p.entry.workspace)
        with fits.open(SAMPLES[sample]) as hdus:
            if unit:
                hdus[1].header.update(TUNIT1=unit, TUNIT2=unit)
            hdus[1].header.update(cards)
            hdus.writeto(entry.result)
        entry.download_token(900)
    return entry


def selection(p):
    rows = p.client.get(PRODUCTS, headers=p.headers).json["products"]
    return dict(csrf=p.form["csrf"], revision=p.form["revision"], selection=[
        f'{row["entry"]["id"]}:{row["entry"]["revision"]}:{row["token"]}' for row in rows
    ])


def test_bulk_binds_sessions_revisions_and_distinct_occurrences(ready):
    p = ready
    second = another_product(p)
    form = selection(p)
    refs = form["selection"]
    assert len(refs) == 2 and refs[0] != refs[1]
    other = p.app.test_client()
    csrf, headers = credentials(other)
    assert other.get(PRODUCTS, headers=p.headers).status_code == 403
    assert other.get(PRODUCTS, headers=headers).json == {"products": []}
    assert other.post(BULK, headers=headers, data=dict(form, csrf=csrf, revision="")).status_code == 404
    assert p.client.post(BULK, data=form).status_code == 403
    for changes, status in [
        ({"csrf": csrf}, 403), ({"revision": ""}, 409), ({"path": "/tmp/path"}, 400),
        ({"selection": []}, 400), ({"selection": refs * 2}, 400), ({"selection": ["bad"]}, 400),
        ({"selection": [refs[0], refs[1].replace(":1:", ":2:")]}, 409),
    ]:
        assert p.client.post(BULK, headers=p.headers, data=form | changes).status_code == status
    for limit, value in [("FITS_MAX_FILES", 1), ("FITS_MAX_BYTES", second.result.stat().st_size), ("FITS_MAX_SAMPLES", 2048)]:
        p.app.config[limit] = value
        assert p.client.post(BULK, headers=p.headers, data=form).status_code == 413
        p.app.config[limit] = None
    assert viewer_url(p.client) == p.previous
    assert p.client.post(BULK, headers=p.headers, data=form).json == {"opened": True}
    url = viewer_url(p.client)
    assert url != p.previous and other.get(url).status_code == 404
    first, last = p.client.get(url).json["observations"]
    assert first["filename"] == last["filename"] and first["mjd"] == last["mjd"]
    assert first["id"] != last["id"]
    assert p.client.post(BULK, headers=p.headers, data=form).status_code == 409
    assert selection(p) == form


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("change", ["expired", "reset", "recalibrated", "replaced", "removed"])
def test_bulk_rejects_one_obsolete_product_without_partial_publication(ready, change, when, monkeypatch):
    p = ready
    second = another_product(p)
    form = selection(p)

    def invalidate():
        with p.reviews.lock:
            if change == "expired":
                second.download_deadline = 0
            elif change == "reset":
                p.reviews.reset(second)
            elif change == "recalibrated":
                p.reviews.set_calibration(second, True)
            elif change == "removed":
                p.reviews._remove(second.identifier)
            else:
                second.result.unlink()
                second.result.write_bytes(SAMPLES[-1].read_bytes())

    load = routes.load_dataset

    def interrupt(*args, **kwargs):
        assert when == "during"
        dataset = load(*args, **kwargs)
        invalidate()
        return dataset

    if when == "before":
        invalidate()
    monkeypatch.setattr(routes, "load_dataset", interrupt)
    response = p.client.post(BULK, headers=p.headers, data=form)
    assert response.status_code in (404, 409)
    assert "Selection 2" in response.json["error"]
    if change != "removed":
        assert second.filename in response.json["error"]
    assert viewer_url(p.client) == p.previous
    assert selection(p)["selection"] == form["selection"][:1]
    assert p.client.get(p.result["download"]).status_code == 200


def test_bulk_checks_native_series_before_replacement(ready):
    p = ready
    another_product(p, unit="K")
    another_product(p, unit="Jy")
    another_product(p, unit="K", sample=1)
    form = selection(p)
    _, kelvin, jy, other = form["selection"]
    form["selection"] = [kelvin, jy]
    response = p.client.post(BULK, headers=p.headers, data=form)
    assert response.status_code == 422 and response.json["kind"] == "unit_mismatch"
    assert "K" in response.json["error"] and "Jy" in response.json["error"]
    assert viewer_url(p.client) == p.previous
    form["selection"] = [kelvin, other]
    assert p.client.post(BULK, headers=p.headers, data=form).json == {"opened": True}
    assert len(p.client.get(viewer_url(p.client)).json["observations"]) == 2


@pytest.mark.parametrize(("cards", "kind"), [
    ({"MOLECULE": "another transition"}, "transition_mismatch"),
    ({"SPECSYS": "BARYCENT"}, "velocity_frame_mismatch"),
    ({"HIERARCH GRIDMATCH": False}, "incompatible_grid"),
])
def test_bulk_reports_native_viewer_incompatibility(ready, cards, kind):
    p = ready
    another_product(p, **cards)
    response = p.client.post(BULK, headers=p.headers, data=selection(p))
    assert response.status_code == 422 and response.json["kind"] == kind
    assert viewer_url(p.client) == p.previous


def test_bulk_cannot_substitute_a_renewed_product(ready):
    p = ready
    second = another_product(p)
    original = selection(p)
    second.download_deadline = 0
    second.download_token(900)
    assert p.client.post(BULK, headers=p.headers, data=original).status_code == 404
    assert viewer_url(p.client) == p.previous
    assert p.client.post(BULK, headers=p.headers, data=selection(p)).json == {"opened": True}
