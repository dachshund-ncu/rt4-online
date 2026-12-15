from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import re
from threading import Event
from zipfile import ZipFile

import pytest
from ncu_salsa_rt4.calibration import InvalidCalibrationError

from rt4_simple_fits_viewer import ssddr
from rt4_simple_fits_viewer.ssddr import calibration_tables, review_routes


META = dict(source="example", utc="2018-01-01T00:00:00", mjd=58119.0, channels=4096,
            pairs=[dict(id=f"prepared.{i}", number=i + 1, members=[]) for i in range(2)],
            bbcs=[dict(slot=slot, hardware=slot, rest_mhz=6668.5) for slot in (1, 2, 3)],
            compatible=[[left, right] for left in (1, 2, 3) for right in (1, 2, 3)])


@pytest.fixture
def online(monkeypatch, tmp_path):
    blocked, resume = Event(), Event()

    def worker(directory, _astronomy_dir, *, operation):
        if operation == "prepare":
            assert sorted(path.name for path in directory.iterdir()) == ["mode.txt", "observation.tar.bz2"]
            assert (directory / "mode.txt").read_text(encoding="ascii") == "on-off"
            output = directory / "review"
            output.mkdir()
            (output / "metadata.json").write_text(json.dumps(META), encoding="utf-8")
        else:
            if blocked.is_set():
                assert resume.wait(5)
            (directory / "new-cache.pickle").write_bytes(b"mock numeric cache")
            (directory / "view.json").write_text("{}", encoding="utf-8")
            (directory / "reduced.fits").write_bytes(b"mock FITS")
        return 0

    monkeypatch.setattr(review_routes, "run_worker", worker)
    monkeypatch.setattr(review_routes, "validate_archive", lambda _: None)
    monkeypatch.setattr(ssddr.ViewWorker, "run", lambda self, directory: worker(directory, None, operation="view"))
    app = ssddr.create_app(config={"TESTING": True, "SSDDR_BBC_DEFAULTS": (2, 4),
                                  "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "caltabs", "SSDDR_CALIBRATION_REFRESH": False})
    storage = app.extensions["ssddr_storage"]
    yield app, Path(storage.name), blocked, resume
    storage.cleanup()


def open_online(app):
    client = app.test_client()
    page = client.get("/").data
    token = re.search(rb'data-csrf="([0-9a-f]+)"', page).group(1).decode()
    return client, {"X-CSRF-Token": token}


def add(client, headers, calibration="off"):
    return client.post("/review", headers=headers,
                       data={"archive": (BytesIO(b"raw"), "../../observation.tar.bz2"), "mode": "on-off",
                             **({"table_calibration": calibration} if calibration else {})})


def prepare(client, headers, calibration="off"):
    response = add(client, headers, calibration)
    if response.status_code != 200:
        return response
    return call(client, headers, response.json["entry"], "open")


def call(client, headers, state, operation="command", **data):
    return client.post(f"/review/{state['id']}/{operation}", headers=headers,
                       json=dict(revision=state["revision"], **data))


def action(client, headers, state, pol, name, **data):
    response = call(client, headers, state, action=name, pol=pol, **data)
    assert response.status_code == 200, response.json
    return response.json["state"]


def test_defaults_override_stage_order_and_removed_replay(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    assert b'replay' not in client.get("/").data
    assert client.post("/reduce").status_code == 404
    assert prepare(client, {}).status_code == 403
    state = prepare(client, headers).json["state"]
    assert state["polarizations"]["LHC"]["bbc"] == 2
    assert state["polarizations"]["RHC"]["bbc"] is None
    assert not state["rhc_unlocked"]
    state = action(client, headers, state, "RHC", "bbc", slot=3)
    assert state["polarizations"]["RHC"]["bbc"] == 3 and state["stage"] == "LHC"
    assert call(client, headers, state, pol="RHC", action="accept", pair="prepared.0").status_code == 422
    state = action(client, headers, state, "LHC", "bbc", slot=3)
    assert state["polarizations"]["LHC"]["bbc"] == 3
    assert app.config["SSDDR_BBC_DEFAULTS"] == (2, 4)
    assert call(client, headers, state, pol="LHC", action="summary").status_code == 422
    assert state["polarizations"]["LHC"]["scan_fit"]["degree"] == 10


def test_superseded_worker_cannot_publish(online):
    app, root, blocked, resume = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    other = app.test_client()
    assert call(other, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0").status_code == 403
    with client.session_transaction() as browser_session:
        owner = browser_session["owner"]
    with other.session_transaction() as browser_session:
        browser_session["owner"] = owner
    blocked.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(call, other, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0")
        try:
            # The worker has the checked-out revision once its request snapshot exists.
            from time import monotonic, sleep
            until = monotonic() + 4
            while not list(root.glob("job-*/request.pickle")) and monotonic() < until:
                sleep(0.01)
            assert list(root.glob("job-*/request.pickle"))
            updated = action(client, headers, state, "LHC", "bbc", slot=3)
        finally:
            resume.set()
        response = job.result(timeout=5)
    assert response.status_code == 409 and response.json["state"] == updated
    assert not list(root.glob("review-*/data/cache.pickle"))


def test_scan_review_parts_preserve_revision_and_command_validation(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    response = call(client, headers, state, "preview", pol="LHC", view="scan",
                    pair="prepared.0", parts=["scan", "stack"])
    assert response.json == dict(revision=state["revision"], plots={})
    assert call(client, headers, state, pol="LHC", action="accept",
                pair="prepared.0", parts=["members"]).status_code == 422
    assert call(client, headers, state, "preview", pol="LHC", view="combined",
                parts=["stack"]).status_code == 422
    response = call(client, headers, state, pol="LHC", action="accept", pair="prepared.0", parts=["stack"])
    assert response.json["state"]["polarizations"]["LHC"]["order"] == ["prepared.0"]
    assert call(client, headers, state, "preview", pol="LHC", view="scan",
                pair="prepared.0", parts=["scan"]).status_code == 409


def test_current_download_is_revoked_when_one_polarization_changes(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    for pol, slot in (("LHC", 2), ("RHC", 3)):
        state = action(client, headers, state, pol, "bbc", slot=slot)
        state = action(client, headers, state, pol, "fit_scan", pair="prepared.0", degree=1, edge=.01, bounds=[[1, 20]])
        state = action(client, headers, state, pol, "accept", pair="prepared.0")
        state = action(client, headers, state, pol, "summary")
        state = action(client, headers, state, pol, "confirm")
    download = call(client, headers, state, "export").json["download"]
    assert client.get(download).data == b"mock FITS"
    assert open_online(app)[0].get(download).status_code == 404
    state = action(client, headers, state, "RHC", "reject", pair="prepared.1")
    assert client.get(download).status_code == 404
    assert state["polarizations"]["RHC"]["summary"]
    assert not state["polarizations"]["RHC"]["confirmed"]
    assert call(client, headers, state, "export").status_code == 422
    state = action(client, headers, state, "RHC", "confirm")
    download = call(client, headers, state, "export").json["download"]
    assert client.get(download).data == b"mock FITS"
    state = action(client, headers, state, "RHC", "reject", pair="prepared.0")
    assert state["polarizations"]["LHC"]["confirmed"]
    assert not state["polarizations"]["RHC"]["summary"]
    assert client.get(download).status_code == 404
    assert call(client, headers, state, "export").status_code == 422


def test_local_calibration_tables_are_private_and_apply_to_the_selected_pol(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers, calibration=None).json["state"]
    route = f"/review/{state['id']}/calibration"
    assert state["automatic_calibration"]

    def files(revision, first=b"8118 2\n8120 4\n"):
        return {"revision": revision, "band": "CALTAB_M", "lhc": (BytesIO(first), "lhc.txt"),
                "rhc": (BytesIO(b"8118 5\n8120 7\n"), "rhc.txt")}

    assert open_online(app)[0].post(route, headers=headers, data=files(state["revision"])).status_code == 403
    assert client.post(route, headers=headers, data=files(state["revision"], b"invalid")).status_code == 422
    response = client.post(route, headers=headers, data=files(state["revision"]))
    assert response.status_code == 200
    assert client.post(route, headers=headers, data=files(state["revision"])).status_code == 409
    state = response.json["state"]
    assert state["available_tables"] == {"CALTAB_M": [5.9, 7.0]}
    state = action(client, headers, state, "LHC", "accept", pair="prepared.0")
    state = action(client, headers, state, "LHC", "summary")
    assert (state["polarizations"]["LHC"]["factor"], state["polarizations"]["LHC"]["table"]) == (3, "CALTAB_M")
    assert state["polarizations"]["RHC"]["factor"] is None
    state = action(client, headers, state, "LHC", "calibrate", factor=1.5)
    assert (state["polarizations"]["LHC"]["factor"], state["polarizations"]["LHC"]["table"]) == (1.5, None)


def test_remote_calibration_retries_a_partial_pair_before_caching(online, monkeypatch):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers, calibration=None).json["state"]
    shares = calibration_tables.DESKTOP_SHARES["CALTAB_M"]
    calls = []

    def fetch(share):
        calls.append(share)
        if len(calls) == 2:
            raise TimeoutError("RHC table unavailable")
        return b"8118 2\n8120 4\n"

    monkeypatch.setattr(calibration_tables, "fetch_table", fetch)
    assert call(open_online(app)[0], headers, state, "calibration/fetch", pol="LHC").status_code == 403
    response = call(client, headers, state, "calibration/fetch", pol="LHC")
    assert response.status_code == 503
    assert response.json["kind"] == "calibration_download"
    assert call(client, headers, state, "calibration/fetch", pol="LHC").json["source"] == "fetched"
    assert call(client, headers, state, "calibration/fetch", pol="LHC").status_code == 409
    neighbor = prepare(client, headers, calibration=None).json["state"]
    neighbor = action(client, headers, neighbor, "LHC", "accept", pair="prepared.0")
    neighbor = action(client, headers, neighbor, "LHC", "summary")
    assert neighbor["polarizations"]["LHC"]["factor"] == 3
    assert neighbor["polarizations"]["LHC"]["table"] == "CALTAB_M"
    assert calls == list(shares) * 2


def test_remote_calibration_distinguishes_invalid_tables_from_out_of_band(online, monkeypatch):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers, calibration=None).json["state"]
    monkeypatch.setattr(calibration_tables, "fetch_table", lambda share: b"<html>not a table</html>")
    response = call(client, headers, state, "calibration/fetch", pol="LHC")
    assert response.status_code == 422 and response.json["kind"] == "calibration_invalid"
    monkeypatch.setattr(review_routes, "rest_frequency", lambda workspace, pol: 7500)
    response = call(client, headers, state, "calibration/fetch", pol="LHC")
    assert response.status_code == 422 and response.json["kind"] == "calibration_coverage"


def test_due_calibration_pair_remains_usable_until_atomic_replacement(tmp_path, monkeypatch):
    band = "CALTAB_M"
    first_share, second_share = calibration_tables.DESKTOP_SHARES[band]
    original = {first_share: b"8118 2\n8120 4\n", second_share: b"8118 6\n8120 8\n"}
    replacement = {first_share: b"8118 4\n8120 8\n", second_share: b"8118 7\n8120 9\n"}
    now = 1_760_000_000
    monkeypatch.setattr(calibration_tables, "time", lambda: now)
    monkeypatch.setattr(calibration_tables, "fetch_table", original.__getitem__)
    cache = calibration_tables.CalibrationCache(tmp_path)
    pinned, source = cache.acquire(band)
    assert source == "fetched"
    saved = tmp_path / f"{band}.json"
    original_bytes = saved.read_bytes()

    cache = calibration_tables.CalibrationCache(tmp_path)
    assert cache.acquire(band, refresh=True) == (pinned, "cached")
    now += calibration_tables.CACHE_SECONDS
    started, release = Event(), Event()

    def fetch(share):
        if share == second_share:
            started.set()
            assert release.wait(5)
        return replacement[share]

    monkeypatch.setattr(calibration_tables, "fetch_table", fetch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        refresh = pool.submit(cache.acquire, band, refresh=True)
        try:
            assert started.wait(5)
            assert cache.acquire(band) == (pinned, "cached")
            assert saved.read_bytes() == original_bytes
        finally:
            release.set()
        published, source = refresh.result(timeout=5)

    assert source == "fetched" and published != pinned
    assert calibration_tables.CalibrationCache(tmp_path).available(band) == published
    arguments = dict(rest_mhz=6668.5, observation_mjd=58119, polarization="LHC")
    assert pinned.evaluate(**arguments).factor == 3
    assert published.evaluate(**arguments).factor == 6

    now += calibration_tables.CACHE_SECONDS
    published_bytes = saved.read_bytes()
    monkeypatch.setattr(calibration_tables, "fetch_table",
                        lambda share: original[share] if share == first_share else b"invalid")
    with pytest.raises(InvalidCalibrationError):
        cache.acquire(band, refresh=True)
    assert cache.available(band) == published
    assert saved.read_bytes() == published_bytes
    assert cache.acquire(band, refresh=True) == (published, "cached")


def test_missing_calibration_pair_download_is_shared(tmp_path, monkeypatch):
    band = "CALTAB_M"
    cache = calibration_tables.CalibrationCache(tmp_path)
    started, release = Event(), Event()
    calls = []

    def fetch(share):
        calls.append(share)
        started.set()
        assert release.wait(5)
        return b"8118 2\n8120 4\n"

    monkeypatch.setattr(calibration_tables, "fetch_table", fetch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        background = pool.submit(cache.acquire, band, refresh=True)
        try:
            assert started.wait(5)
            requested = pool.submit(cache.acquire, band)
        finally:
            release.set()
        tables, source = background.result(timeout=5)
        assert source == "fetched"
        assert requested.result(timeout=5) == (tables, "cached")
    assert calls == list(calibration_tables.DESKTOP_SHARES[band])


def test_removing_entry_rejects_late_science_and_preserves_neighbors(online):
    app, root, blocked, resume = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    neighbor = add(client, headers).json["entry"]
    assert state["id"] != neighbor["id"] and state["filename"] == neighbor["filename"]
    blocked.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(call, client, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0")
        try:
            from time import monotonic, sleep
            until = monotonic() + 4
            while not list(root.glob("job-*/request.pickle")) and monotonic() < until:
                sleep(0.01)
            assert list(root.glob("job-*/request.pickle"))
            url = f"/review/{state['id']}"
            assert open_online(app)[0].delete(url, headers=headers, json={"revision": state["revision"]}).status_code == 403
            assert client.delete(url, headers=headers, json={"revision": state["revision"]}).json == {"removed": state["id"]}
        finally:
            resume.set()
        assert task.result(timeout=5).json["kind"] == "gone"
    assert not (root / f"review-{state['id']}").exists()
    assert (root / f"review-{neighbor['id']}" / "observation.tar.bz2").exists()


def test_zip_includes_only_completed_entries_and_resolves_filename_collisions(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    completed = []
    for _ in range(2):
        state = prepare(client, headers).json["state"]
        for pol, slot in (("LHC", 2), ("RHC", 3)):
            state = action(client, headers, state, pol, "bbc", slot=slot)
            state = action(client, headers, state, pol, "accept", pair="prepared.0")
            state = action(client, headers, state, pol, "summary")
            state = action(client, headers, state, pol, "confirm")
        completed.append(state)
    add(client, headers)
    first, second = [call(client, headers, state, "export").json["download"] for state in completed]

    def zip_names(plan=None):
        response = client.post("/review/fits.zip", headers=headers, json=plan)
        assert response.status_code == 200
        with ZipFile(BytesIO(response.data)) as archive:
            return archive.namelist()

    plan = client.get("/review/fits.zip", headers=headers).json
    assert plan == {"total": 3, "ready": [{"id": item["id"], "revision": item["revision"]} for item in completed]}
    assert zip_names(plan) == ["example_581190000.fits", "example_581190000-2.fits"]
    action(client, headers, completed[0], "LHC", "reject", pair="prepared.0")
    assert client.get(first).status_code == 404
    assert client.get(second).status_code == 200
    assert client.post("/review/fits.zip", headers=headers, json=plan).status_code == 409
    assert zip_names() == ["example_581190000.fits"]
