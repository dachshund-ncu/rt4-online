from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import pickle
from queue import Queue
import re
from threading import Event, current_thread
from time import monotonic, sleep
from zipfile import ZipFile

import pytest
from ncu_salsa_rt4.calibration import InvalidCalibrationError
from ncu_salsa_rt4.reduction import BaselineSupportError

from rt4_online import ssddr
from rt4_online.ssddr import calibration_tables, review_routes, worker


REST = dict(policy="legacy_bounded", digest="mock", version="2.0", observation="prepared")
META = dict(rest=REST, source="example", utc="2018-01-01T00:00:00", mjd=58119.0, channels=4096,
            pairs=[dict(id=f"prepared.{i}", number=i + 1, members=[]) for i in range(2)],
            bbcs=[dict(slot=slot, hardware=slot, rest_mhz=6668.5) for slot in (1, 2, 3)],
            compatible=[[left, right] for left in (1, 2, 3) for right in (1, 2, 3)])


@pytest.fixture
def online(monkeypatch, tmp_path, request):
    blocked, resume = Event(), Event()

    def worker(directory, _astronomy_dir, *, operation):
        if operation == "prepare":
            assert sorted(path.name for path in directory.iterdir()) == ["observation.tar.bz2", "tuning.json"]
            tuning = json.loads((directory / "tuning.json").read_bytes())
            assert tuning["mode"] == "on-off"
            output = directory / "review"
            output.mkdir()
            meta = dict(META, rest=dict(REST, policy=tuning["rest_policy"]))
            (output / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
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
    config = {"TESTING": True, "SSDDR_BBC_DEFAULTS": (2, 4),
              "SSDDR_WORKSPACE_DIR": tmp_path / "workspaces", "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "caltabs",
              "SSDDR_CALIBRATION_REFRESH": False}
    if hasattr(request, "param"):
        config["SSDDR_WORKERS"] = request.param
    app = ssddr.create_app(config=config)
    storage = app.extensions["ssddr_storage"]
    yield app, Path(storage.name), blocked, resume
    storage.cleanup()


def test_standalone_reducer_header(online):
    app, *_ = online
    client = app.test_client()
    page = client.get("/").text
    assert page.count('class="app-header"') == page.count('id="theme-select"') == 1
    assert 'id="applications"' not in page and "data-theme-choice" not in page
    assert "SSDDR Online" in page and 'id="menu-fit-settings"' in page
    for asset in ("theme.js", "topbar.css", "logo-umk-en.png", "deathstardeleter.svg"):
        assert client.get(f"/topbar/static/{asset}").status_code == 200


def open_online(app):
    client = app.test_client()
    page = client.get("/").data
    token = re.search(rb'data-csrf="([0-9a-f]+)"', page).group(1).decode()
    return client, {"X-CSRF-Token": token}


def add(client, headers, calibration="off"):
    return client.post("/review", headers=headers,
                       data={"archive": (BytesIO(b"raw"), "../../observation.tar.bz2"), "mode": "on-off",
                             **({"table_calibration": calibration} if calibration else {})})


def checked(response, field, status=200, *, kind=None):
    assert response.mimetype == "application/json", (response.status_code, response.mimetype)
    body = response.json
    assert isinstance(body, dict), (response.status_code, type(body))
    assert (response.status_code, body.get("kind")) == (status, kind), body
    assert isinstance(body.get(field), str if field in ("download", "error") else dict), body
    return body[field]


def export_url(client, headers, state):
    return checked(call(client, headers, state, "export"), "download")


def prepare(client, headers, calibration="off"):
    response = add(client, headers, calibration)
    entry = checked(response, "entry")
    checked(call(client, headers, entry, "open"), "entry", 202)
    return wait_start(client, headers, entry)


def wait_start(client, headers, entry, timeout=5, *, expected="state", status=200):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        response = client.get(f"/review/{entry['id']}/open", headers=headers)
        if response.status_code != 202:
            assert checked(response, expected, status)["id"] == entry["id"]
            return response
        assert checked(response, "entry", 202)["job"]["status"] in ("queued", "preparing")
        sleep(0.01)
    pytest.fail("Queued reduction did not finish")


def call(client, headers, state, operation="command", **data):
    return client.post(f"/review/{state['id']}/{operation}", headers=headers,
                       json=dict(revision=state["revision"], **data))


def action(client, headers, state, pol, name, **data):
    response = call(client, headers, state, action=name, pol=pol, **data)
    return checked(response, "state")


@pytest.mark.parametrize(("exception", "kind"), [(BaselineSupportError, "baseline_rejected"), (ValueError, None)])
def test_rejected_baseline_keeps_committed_fit_and_stack(online, monkeypatch, exception, kind):
    app, _, _, _ = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    state = action(client, headers, state, "LHC", "fit_scan", pair="prepared.0", degree=2, edge=.01, bounds=[[200, 3500]])
    state = action(client, headers, state, "LHC", "accept", pair="prepared.0")
    diagnostic = "Baseline order 10 is rank deficient on the selected samples."

    def reject(directory, release):
        raise exception(diagnostic)

    monkeypatch.setattr(worker, "process_view", reject)
    monkeypatch.setattr(ssddr.ViewWorker, "run", lambda self, directory: worker.view(directory, "test"))
    response = call(client, headers, state, action="fit_scan", pol="LHC", pair="prepared.0", parts=["scan"],
                    degree=10, edge=.01, bounds=[[2000, 2020]])
    assert checked(response, "error", 422, kind=kind) == diagnostic
    assert response.json == {"kind": kind, "error": diagnostic}
    assert call(client, headers, state, "open").json["state"] == state


def test_defaults_override_stage_order_and_removed_replay(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    page = client.get("/").text
    assert "Historical — exact replay" in page
    assert "replay" not in page.replace("Historical — exact replay", "")
    assert client.post("/reduce").status_code == 404
    assert add(client, {}).status_code == 403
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
    assert app.config["SSDDR_WORKERS"] == 1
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
    download = export_url(client, headers, state)
    assert client.get(download).data == b"mock FITS"
    assert open_online(app)[0].get(download).status_code == 404
    state = action(client, headers, state, "RHC", "reject", pair="prepared.1")
    assert client.get(download).status_code == 404
    assert state["polarizations"]["RHC"]["summary"]
    assert not state["polarizations"]["RHC"]["confirmed"]
    assert call(client, headers, state, "export").status_code == 422
    state = action(client, headers, state, "RHC", "confirm")
    download = export_url(client, headers, state)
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
    state = action(client, headers, state, "LHC", "confirm")
    state = action(client, headers, state, "RHC", "automatic_calibration", enabled=False)
    left = state["polarizations"]["LHC"]
    assert left["factor"] is None and left["table"] is None and not left["confirmed"]
    assert left["order"] == ["prepared.0"] and state["stage"] == "RHC"
    state = action(client, headers, state, "RHC", "automatic_calibration", enabled=True)
    state = action(client, headers, state, "LHC", "summary")
    assert state["polarizations"]["LHC"]["factor"] == 3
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
    first, second = [export_url(client, headers, state) for state in completed]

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


def test_start_queue_coalesces_and_cancels_without_publishing_removed_entries(online):
    app, root, blocked, resume = online
    owner, headers = open_online(app)
    other, other_headers = open_online(app)
    running = add(owner, headers).json["entry"]
    canceled = add(owner, headers).json["entry"]
    remaining = add(other, other_headers).json["entry"]

    def status(client, auth, entry):
        return client.get(f"/review/{entry['id']}/open", headers=auth)

    def remove(entry):
        return owner.delete(f"/review/{entry['id']}", headers=headers, json={"revision": entry["revision"]})

    blocked.set()
    try:
        assert call(owner, headers, running, "open").status_code == 202
        deadline = monotonic() + 4
        while status(owner, headers, running).json["entry"]["job"]["status"] != "preparing":
            assert monotonic() < deadline
            sleep(0.01)
        assert call(owner, headers, running, "open").status_code == 202
        assert call(owner, headers, canceled, "open").json["entry"]["job"]["status"] == "queued"
        assert call(owner, headers, canceled, "open").json["entry"]["job"]["status"] == "queued"
        assert call(other, other_headers, remaining, "open").status_code == 202
        assert status(other, other_headers, canceled).status_code == 404
        assert remove(canceled).status_code == 200
        assert remove(running).status_code == 200
    finally:
        resume.set()

    result = wait_start(other, other_headers, remaining)
    assert result.status_code == 200
    assert result.json["state"]["revision"] == 1
    assert result.json["state"]["job"]["queue_wait_ms"] >= 0
    assert result.json["plots"] == {}
    assert status(owner, headers, running).status_code == 404
    assert status(owner, headers, canceled).status_code == 404
    assert {directory.name for directory in root.glob("review-*")} == {f"review-{remaining['id']}"}


def test_workspace_is_disk_backed_and_admission_is_per_session(online):
    app, root, _, _ = online
    client, headers = open_online(app)
    other, other_headers = open_online(app)
    state = prepare(client, headers).json["state"]
    state = action(client, headers, state, "LHC", "fit_scan", pair="prepared.0",
                   degree=1, edge=.01, bounds=[[1, 20]])
    directory = root / f"review-{state['id']}"
    assert (directory / "observation.tar.bz2").read_bytes() == b"raw"
    assert (directory / "state.pickle").stat().st_size > 0
    (directory / "data/cache.pickle").unlink()
    resumed = call(client, headers, state, "open")
    assert resumed.status_code == 200 and resumed.json["state"] == state
    for _ in range(199):
        assert add(client, headers).status_code == 200
    assert add(other, other_headers).status_code == 200
    assert len(list(root.glob("review-*/observation.tar.bz2"))) == 201
    assert len(list(root.glob("review-*/state.pickle"))) == 1
    assert client.get("/").data.count(b"observation.tar.bz2") == 200
    assert other.get("/").data.count(b"observation.tar.bz2") == 1



@pytest.mark.parametrize("online", (2, 4), indirect=True)
def test_parallel_starts_use_private_view_workers_and_leave_excess_queued(online, monkeypatch):
    app, _, blocked, resume = online
    worker_count = app.config["SSDDR_WORKERS"]
    started = Queue()
    original_view = ssddr.ViewWorker.run

    def view(worker, directory):
        with (directory / "request.pickle").open("rb") as stream:
            workspace, _, _, _, _ = pickle.load(stream)
        filename = workspace.metadata["filename"]
        started.put((worker, filename))
        status = original_view(worker, directory)
        (directory / "view.json").write_text(json.dumps({"fixture": filename}), encoding="utf-8")
        return status

    monkeypatch.setattr(ssddr.ViewWorker, "run", view)
    entries = []
    for index in range(worker_count + 1):
        client, headers = open_online(app)
        name = f"parallel-{index}.tar.bz2"
        response = client.post("/review", headers=headers,
                               data={"archive": (BytesIO(b"raw"), name), "mode": "on-off"})
        entries.append((client, headers, response.json["entry"]))

    blocked.set()
    try:
        for client, headers, entry in entries:
            assert call(client, headers, entry, "open").status_code == 202
        active_views = [started.get(timeout=4) for _ in range(worker_count)]
        assert len({worker for worker, _ in active_views}) == worker_count
        assert {filename for _, filename in active_views} == {entry["filename"] for _, _, entry in entries[:-1]}
        client, headers, entry = entries[-1]
        status = client.get(f"/review/{entry['id']}/open", headers=headers)
        assert status.status_code == 202
        assert status.json["entry"]["job"]["status"] == "queued"
    finally:
        resume.set()

    for client, headers, entry in entries:
        result = wait_start(client, headers, entry)
        assert result.status_code == 200
        assert result.json["plots"] == {"fixture": entry["filename"]}
        assert result.json["state"]["id"] == entry["id"]


def calibrated_entry(client, headers, calibration=None):
    state = prepare(client, headers, calibration).json["state"]
    for pol, slot in (("LHC", 2), ("RHC", 3)):
        state = action(client, headers, state, pol, "bbc", slot=slot)
        state = action(client, headers, state, pol, "accept", pair="prepared.0")
        state = action(client, headers, state, pol, "reject", pair="prepared.1")
        state = action(client, headers, state, pol, "summary")
        state = action(client, headers, state, pol, "edit_final", bounds=[[1, 2]])
        state = action(client, headers, state, pol, "calibrate", factor=1.5)
        state = action(client, headers, state, pol, "confirm")
    return state


def test_disable_all_is_private_persistent_and_revokes_manual_overrides(online):
    app, _, _, _ = online
    client, headers = open_online(app)
    other, other_headers = open_online(app)
    foreign = add(other, other_headers, None).json["entry"]
    ready = calibrated_entry(client, headers, "off")
    url = export_url(client, headers, ready)
    pending = add(client, headers, None).json["entry"]
    partial = prepare(client, headers, None).json["state"]
    partial = action(client, headers, partial, "LHC", "accept", pair="prepared.0")
    assert client.post("/review/disable-calibration").status_code == 403
    assert other.post("/review/disable-calibration", headers=headers).status_code == 403
    assert client.get(url).status_code == 200
    entries = client.post("/review/disable-calibration", headers=headers).json["entries"]
    assert {e["id"] for e in entries} == {ready["id"], pending["id"], partial["id"]}
    assert all(not e["automatic_calibration"] and not e.get("completed") for e in entries)
    assert entries[0]["needs_finalization"] and not entries[0]["export_current"]
    assert client.get(url).status_code == 404
    assert client.get("/review/fits.zip", headers=headers).json["ready"] == []
    assert call(client, headers, ready, "export").status_code == 409
    assert call(client, headers, entries[0], "export").status_code == 422
    assert client.post("/review/disable-calibration", headers=headers).json["entries"] == entries
    resumed = call(client, headers, ready, "open").json["state"]
    for pol, before in ready["polarizations"].items():
        after = resumed["polarizations"][pol]
        for field in ("order", "decisions", "final", "summary"):
            assert after[field] == before[field]
        assert after["factor"] is None and after["table"] is None and not after["confirmed"]
    assert call(client, headers, partial, "open").json["state"]["polarizations"] == partial["polarizations"]
    assert call(client, headers, pending, "open", automatic_calibration=True).status_code == 409
    assert call(client, headers, entries[1], "open").status_code == 202
    assert not wait_start(client, headers, entries[1]).json["state"]["automatic_calibration"]
    assert call(other, other_headers, foreign, "open").json["entry"]["automatic_calibration"]
    # Finish the other session's queued preparation before tearing down its storage.
    assert wait_start(other, other_headers, foreign).status_code == 200


def test_reset_keeps_only_raw_and_preference(online):
    app, root, _, _ = online
    client, headers = open_online(app)
    ready = calibrated_entry(client, headers)
    neighbor = prepare(client, headers).json["state"]
    url = export_url(client, headers, ready)
    directory = root / ("review-" + ready["id"])
    raw = directory / "observation.tar.bz2"
    inode = raw.stat().st_ino
    assert call(client, {}, ready, "reset").status_code == 403
    checked(call(client, headers, dict(ready, revision=0), "reset"), "error", 409, kind="stale")
    assert client.get(url).status_code == 200
    reset = checked(call(client, headers, ready, "reset"), "entry")
    assert reset["id"] == ready["id"] and reset["revision"] > ready["revision"]
    assert reset["automatic_calibration"] and not reset["prepared"] and reset["job"] is None
    assert list(directory.iterdir()) == [raw] and raw.stat().st_ino == inode
    assert client.get(url).status_code == 404
    assert checked(call(client, headers, neighbor, "open"), "state") == neighbor
    assert call(client, headers, reset, "open").status_code == 202
    fresh = wait_start(client, headers, reset).json["state"]
    assert fresh["automatic_calibration"] and fresh["revision"] > reset["revision"]
    assert all(not row["decisions"] and not row["final"] and row["factor"] is None
               for row in fresh["polarizations"].values())


@pytest.mark.parametrize("operation", ["reset", "single", "bulk"])
def test_obsolete_export_cannot_publish_after_workflow_change(online, operation):
    app, root, blocked, resume = online
    client, headers = open_online(app)
    ready = calibrated_entry(client, headers)
    sender = app.test_client()
    with sender.session_transaction() as session:
        session["owner"] = headers["X-CSRF-Token"]
    blocked.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(call, sender, headers, ready, "export")
        try:
            deadline = monotonic() + 4
            while not list(root.glob("job-*/request.pickle")):
                assert monotonic() < deadline
                sleep(.01)
            if operation == "bulk":
                response = client.post("/review/disable-calibration", headers=headers)
            elif operation == "single":
                response = call(client, headers, ready, action="automatic_calibration", enabled=False)
            else:
                response = call(client, headers, ready, "reset")
            assert response.status_code == 200
        finally:
            resume.set()
        assert future.result(timeout=5).status_code == 409
    assert not list(root.glob("review-*/result.fits"))


@pytest.mark.parametrize("reset_running", [True, False])
def test_pending_preparations_follow_bulk_and_reset(online, reset_running):
    app, root, blocked, resume = online
    client, headers = open_online(app)
    blocked.set()
    try:
        for _ in range(3):
            entry = add(client, headers, None).json["entry"]
            assert call(client, headers, entry, "open").status_code == 202
        deadline = monotonic() + 4
        while not list(root.glob("job-*/request.pickle")):
            assert monotonic() < deadline
            sleep(.01)
        running, queued, canceled = client.post("/review/disable-calibration", headers=headers).json["entries"]
        assert running["job"]["status"] == "preparing" and queued["job"]["status"] == "queued"
        reset = [running, canceled] if reset_running else [canceled]
        for item in reset:
            assert call(client, headers, item, "reset").status_code == 200
    finally:
        resume.set()
    assert not wait_start(client, headers, queued).json["state"]["automatic_calibration"]
    if not reset_running:
        assert not wait_start(client, headers, running).json["state"]["automatic_calibration"]
    for item in reset:
        fresh = wait_start(client, headers, item, expected="entry").json["entry"]
        assert fresh["job"] is None and not fresh["prepared"] and not fresh["automatic_calibration"]


def test_rest_preference_is_per_preparation(online):
    app, *_ = online
    client, headers = open_online(app)
    item = add(client, headers).json["entry"]
    for bad in ("legacy", "", None, [], 1):
        assert call(client, headers, item, "open", rest_policy=bad).status_code == 422
    for policy in ("legacy_bounded", "native", "legacy_exact"):
        options = {} if policy == "legacy_bounded" else {"rest_policy": policy}
        reply = call(client, headers, item, "open", **options)
        assert reply.json["entry"]["job"]["rest_policy"] == policy
        state = wait_start(client, headers, item).json["state"]
        assert state["rest"]["policy"] == policy
        restored = call(client, headers, state, "open", rest_policy="native").json["state"]
        assert restored["rest"] == state["rest"]
        item = call(client, headers, state, "reset").json["entry"]
        assert not item["prepared"] and "rest" not in item


def test_tsys_restore_invalidates_stack_and_is_private(online, monkeypatch):
    app, _, _, _ = online

    def reading(i, value):
        return dict(scan_index=i, bbc_slot=2, measured_k=str(value),
                    substituted=False, transition_id="ch3oh_6668")

    monkeypatch.setitem(META, "tsys_readings", {"2": [
        [reading(0, 70), reading(1, 71)], [reading(2, 20), reading(3, 21)],
    ]})
    first, auth = open_online(app)
    second, other_auth = open_online(app)
    state = prepare(first, auth).json["state"]
    assert "tsys_readings" not in state
    assert "Scan 2" in state["polarizations"]["LHC"]["tsys"]["prepared.0"]["reason"]
    denied = dict(pol="LHC", action="accept", pair="prepared.0")
    checked(call(first, auth, state, **denied), "error", 422)
    state = action(first, auth, state, "LHC", "tsys_limit", max_tsys_k=71)
    state = action(first, auth, state, "LHC", "accept", pair="prepared.0")
    assert state["polarizations"]["LHC"]["order"] == ["prepared.0"]
    for client, headers in ((first, auth), (second, other_auth)):
        other = prepare(client, headers).json["state"]
        checked(call(client, headers, other, **denied), "error", 422)
    assert call(second, other_auth, state, pol="LHC", action="tsys_limit", max_tsys_k=99).status_code != 200
    reset = action(first, auth, state, "LHC", "tsys_limit", max_tsys_k=0)
    assert not reset["polarizations"]["LHC"]["order"] and reset["export_block"]
    assert call(first, auth, reset, pol="LHC", action="summary").status_code == 422
    assert call(first, auth, reset, "export").status_code == 422


def test_upload_nonfinite_tsys_is_scoped_to_one_pair_and_slot(tmp_path):
    import tarfile

    from astropy.io import fits
    from astropy.utils import data
    from ncu_salsa_rt4 import FitsSpectrum
    from ncu_salsa_rt4.scan import Scan, ScanLoadError

    from browser_ssddr import setup_astronomy

    salsa = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4"
    source = salsa / "tests/data/archives/g111p25_20220225.tar.bz2"
    kernel = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de430.bsp"
    if not source.is_file() or not data.is_url_in_cache(kernel):
        pytest.skip("Offline upload test requires G111.25, SALSA astronomy fixtures and DE430")
    astronomy = tmp_path / "astronomy"
    setup_astronomy(astronomy, salsa, Path(data.cache_contents()[kernel]),
                    json.loads((salsa / "tests/reference/ssddr/manifest.json").read_bytes()))
    with tarfile.open(source) as raw:
        records = [raw.extractfile(member).read().splitlines(True) for member in raw.getmembers()[:4]]
    for record, left, right in zip(records, ("nan", "40", "30", "36"), (27, 29, 30, 34), strict=True):
        record[15] = f"TSYS 24 46 {left} {right}\n".encode()
    first = tmp_path / "first.DAT"
    first.write_bytes(b"".join(records[0]))
    with pytest.raises(ScanLoadError):
        Scan(first)

    def upload():
        buf = BytesIO()
        with tarfile.open(fileobj=buf, mode="w:bz2") as stream:
            for i, record in enumerate(records):
                payload = b"".join(record)
                member = tarfile.TarInfo(f"member-{i}.DAT")
                member.size = len(payload)
                stream.addfile(member, BytesIO(payload))
        buf.seek(0)
        return client.post("/review", headers=headers, data={
            "archive": (buf, "synthetic.tar.bz2"), "mode": "frequency-switch", "table_calibration": "off",
        })

    app = ssddr.create_app(astronomy_dir=astronomy, config={
        "TESTING": True, "SSDDR_WORKSPACE_DIR": tmp_path / "workspaces",
        "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "caltabs", "SSDDR_CALIBRATION_REFRESH": False,
    })
    client, headers = open_online(app)
    try:
        rest = records[0][8]
        records[0][8] = b"REST nan 6668 6668 6668\n"
        assert upload().status_code == 422
        records[0][8] = rest
        response = upload()
        assert response.status_code == 200, response.json
        entry = response.json["entry"]
        assert call(client, headers, entry, "open").status_code == 202
        ready = wait_start(client, headers, entry, timeout=60)
        assert ready.status_code == 200, ready.json
        state = ready.json["state"]
        bad, good = (pair["id"] for pair in state["pairs"])
        assert state["diagnostics"]["tsys"][0][2] is None
        assert ready.json["plots"]["statistics"]["rms"] is None
        state = action(client, headers, state, "LHC", "tsys_limit", max_tsys_k=2000)
        check = state["polarizations"]["LHC"]["tsys"][bad]
        assert check["hard_rejected"] and "nonfinite" in check["reason"]
        rejected = call(client, headers, state, pol="LHC", action="accept", pair=bad)
        assert rejected.status_code == 422 and "nonfinite" in rejected.json["error"]
        for pol, pair in (("LHC", good), ("RHC", bad)):
            state = action(client, headers, state, pol, "accept", pair=pair)
            assert state["polarizations"][pol]["order"] == [pair]
            state = action(client, headers, state, pol, "summary")
            state = action(client, headers, state, pol, "confirm")
        download = client.get(export_url(client, headers, state))
        assert download.status_code == 200
        dest = tmp_path / "download.fits"
        dest.write_bytes(download.data)
        h = fits.getheader(dest, 1)
        assert (h["TSYS1"], h["TSYS2"]) == (33., 28.)
        assert FitsSpectrum(str(dest)).tsys == 30.5

        # A fresh entry exercises the automatic preparation and publication worker.
        item = upload().json["entry"]
        automatic = client.post("/review/automation", headers=headers, json={
            "id": item["id"], "entries": [item], "settings": {"calibration": "none", "max_tsys_k": 2000},
        })
        assert automatic.status_code == 202, automatic.json
        deadline = monotonic() + 60
        while monotonic() < deadline:
            batch = client.get("/review/automation", headers=headers).json["batch"]
            if batch["done"]:
                break
            sleep(.05)
        assert batch["done"] and batch["completed"] == 1, batch
        current = batch["updates"][0]["entry"]
        with fits.open(BytesIO(client.get(export_url(client, headers, current)).data)) as hdus:
            assert (hdus[1].header["TSYS1"], hdus[1].header["TSYS2"]) == (33., 30.)
            assert hdus["RT4TUNE"].data["SCAN"].tolist() == [3, 4, 1, 2, 3, 4]
    finally:
        app.extensions["ssddr_storage"].cleanup()


def test_retired_x_cache_is_ignored_and_m_still_refreshes(tmp_path, monkeypatch):
    module = calibration_tables
    downloaded = []
    def fetch(share):
        downloaded.append(share)
        return b"8118 2\n8120 4\n"
    monkeypatch.setattr(module, "fetch_table", fetch)
    cache = module.CalibrationCache(tmp_path)
    assert module.band_for(12178.595) is None
    assert module.band_for(6668.518) == "CALTAB_M"
    cache.acquire("CALTAB_M")
    m = tmp_path / "CALTAB_M.json"
    old = tmp_path / "CALTAB_X.json"
    old.write_text(json.dumps(dict(json.loads(m.read_bytes()), band="CALTAB_X")))
    before = old.read_bytes()
    restored = module.CalibrationCache(tmp_path)
    assert restored.available("CALTAB_X") is None
    assert restored.available("CALTAB_M").band == "CALTAB_M"
    with pytest.raises(ValueError, match="retired"):
        restored.acquire("CALTAB_X", refresh=True)
    with pytest.raises(ValueError, match="retired"):
        module.download_pair("CALTAB_X")
    assert old.read_bytes() == before
    now = module.time() + module.CACHE_SECONDS + 1
    monkeypatch.setattr(module, "time", lambda: now)
    pair, _ = restored.acquire("CALTAB_M", refresh=True)
    assert pair.band == "CALTAB_M"
    assert downloaded == list(module.DESKTOP_SHARES["CALTAB_M"]) * 2


def test_x_requests_never_fetch_and_summary_can_finish_in_k(online, monkeypatch):
    app, _, _, _ = online
    monkeypatch.setitem(META, "bbcs", [dict(item, rest_mhz=12178.595) for item in META["bbcs"]])
    monkeypatch.setattr(calibration_tables, "fetch_table", lambda *_: pytest.fail("unexpected table transfer"))
    client, headers = open_online(app)
    state = prepare(client, headers, calibration=None).json["state"]
    url = f"/review/{state['id']}/calibration"
    for band in ("CALTAB_X", "CALTAB_M"):
        files = {"revision": state["revision"], "band": band, "lhc": (BytesIO(b"8118 2\n"), "l"),
                 "rhc": (BytesIO(b"8118 2\n"), "r")}
        response = client.post(url, headers=headers, data=files)
        assert response.status_code == 422 and b"CALTAB_X" in response.data
    reply = client.post(url + "/fetch", headers=headers, json={"revision": state["revision"], "pol": "LHC"})
    assert reply.status_code == 422 and b"Jy/K" in reply.data
    state = action(client, headers, state, "RHC", "bbc", slot=3)
    for pol in ("LHC", "RHC"):
        state = action(client, headers, state, pol, "accept", pair="prepared.0")
        state = action(client, headers, state, pol, "summary")
        row = state["polarizations"][pol]
        assert row["factor"] is row["calibration_block"] is row["calibration_band"] is None
        assert row["table_retired"]
        state = action(client, headers, state, pol, "calibrate", factor=2.5)
        row = state["polarizations"][pol]
        assert row["factor"] == 2.5 and row["table"] is None
        state = action(client, headers, state, pol, "calibrate", factor=None)
        state = action(client, headers, state, pol, "confirm")
    assert not state["export_block"]
    assert all(row["confirmed"] and row["factor"] is None for row in state["polarizations"].values())
    assert call(client, headers, state, "export").status_code == 200


@pytest.mark.parametrize("rest_mhz", [1665., 5900., 7000., 22235.])
def test_unsupported_bbc_can_confirm_in_k_without_blocking_m_diagnostics(online, monkeypatch, rest_mhz):
    app, _, _, _ = online
    monkeypatch.setitem(META, "bbcs", [dict(item, rest_mhz=6668.518 if item["slot"] == 2 else rest_mhz)
                                       for item in META["bbcs"]])
    monkeypatch.setattr(calibration_tables, "fetch_table", lambda *_: pytest.fail("unexpected table transfer"))
    client, headers = open_online(app)
    state = prepare(client, headers, calibration=None).json["state"]
    state = action(client, headers, state, "LHC", "bbc", slot=1)
    state = action(client, headers, state, "RHC", "bbc", slot=2)
    reply = call(client, headers, state, "calibration/fetch", pol="LHC")
    assert reply.status_code == 422 and reply.json["kind"] == "calibration_coverage"
    for pol in ("LHC", "RHC"):
        state = action(client, headers, state, pol, "accept", pair="prepared.0")
        state = action(client, headers, state, pol, "summary")
        row = state["polarizations"][pol]
        if pol == "LHC":
            assert row["factor"] is row["calibration_block"] is row["calibration_band"] is None
            state = action(client, headers, state, pol, "confirm")
        else:
            assert row["calibration_band"] == "CALTAB_M"
            assert "RHC needs a calibration table" in row["calibration_block"]


def test_mixed_mode_raw_queue_and_resume(tmp_path):
    from astropy.io import fits
    from astropy.utils import data
    from browser_ssddr import setup_astronomy

    salsa = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4"
    source = salsa / "tests/sample_data"
    paths = [source / name for name in ("fs/cepa_8_20190716.tar.bz2", "ps/w49n16ps_20180421.tar.bz2",
                                        "fs/cepa_12_20180713.tar.bz2", "fs/cepa_12_20180511.tar.bz2")]
    kernel = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de430.bsp"
    if not all(path.is_file() for path in paths) or not data.is_url_in_cache(kernel):
        pytest.skip("Offline RT4-075 integration requires SALSA qualification data and DE430")
    astronomy = tmp_path / "astronomy"
    setup_astronomy(astronomy, salsa, Path(data.cache_contents()[kernel]),
                    json.loads((salsa / "tests/reference/ssddr/manifest.json").read_bytes()))
    app = ssddr.create_app(astronomy_dir=astronomy, config={
        "TESTING": True, "SSDDR_WORKSPACE_DIR": tmp_path / "workspaces",
        "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "caltabs", "SSDDR_CALIBRATION_REFRESH": False,
    })
    client, headers = open_online(app)
    try:
        entries = []
        for path in paths:
            response = client.post("/review", headers=headers, data={
                "archive": (BytesIO(path.read_bytes()), path.name), "table_calibration": "off"})
            assert response.status_code == 200, response.json
            entry = response.json["entry"]
            assert entry["observing_mode"] == "auto"
            entries.append(dict(id=entry["id"], revision=entry["revision"]))
        url = "/review/automation"
        response = client.post(url, headers=headers, json=dict(id="mixed", entries=entries, bbcs=[1, 2]))
        assert response.status_code == 202
        deadline = monotonic() + 120
        while monotonic() < deadline:
            batch = client.get(url, headers=headers).json["batch"]
            if batch["done"]:
                break
            sleep(.1)
        updates = batch["updates"]
        assert batch["done"] and batch["completed"] == 3, [u["error"] for u in updates]
        assert "Tsys" in updates[-1]["error"]
        assert [u["mode_info"]["origin"] for u in updates] == ["automatic"] * 2 + ["fallback"] * 2
        for index, item in enumerate(updates[:3]):
            state = call(client, headers, item["entry"], "open").json["state"]
            assert state["mode_info"] == item["mode_info"]
            exported = export_url(client, headers, state)
            with fits.open(BytesIO(client.get(exported).data)) as hdus:
                assert hdus[1].header["TUNMODE"] == ("on_off" if index == 1 else "frequency_switch")
                assert len(hdus[1].data) == (4096 if index == 1 else 2048)
            if index == 1:
                manual = action(client, headers, state, "LHC", "observing_mode", mode="on-off")
                assert manual["completed"] and manual["mode_info"]["origin"] == "manual"
                assert call(client, headers, manual, "open").json["state"]["mode_info"] == manual["mode_info"]
                changed = action(client, headers, manual, "LHC", "observing_mode", mode="frequency-switch", discard=True)
                assert changed["mode_info"]["conflict"] and not changed["completed"]
                assert client.get(exported).status_code != 200
                resumed = action(client, headers, changed, "LHC", "observing_mode", mode="auto")
                assert resumed["observing_mode"] == "on-off"
        fs = updates[0]["entry"]
        replacement = dict(id=fs["id"], revision=fs["revision"], mode="on-off")
        response = client.post(url, headers=headers, json=dict(
            id="override", entries=[replacement], mode="frequency-switch", replace=True))
        assert response.status_code == 202
        deadline = monotonic() + 60
        while monotonic() < deadline:
            batch = client.get(url, headers=headers).json["batch"]
            if batch["done"]:
                break
            sleep(.1)
        item, = batch["updates"]
        assert item["status"] == "completed", item["error"]
        assert item["mode_info"]["conflict"] and item["mode_info"]["effective"] == "on_off"
        assert item["mode_info"]["detection"] == fs["mode_info"]["detection"]
        exported = export_url(client, headers, item["entry"])
        with fits.open(BytesIO(client.get(exported).data)) as hdus:
            assert hdus[1].header["TUNMODE"] == "on_off" and len(hdus[1].data) == 4096
    finally:
        app.extensions["ssddr_storage"].cleanup()


@pytest.mark.parametrize("suggestion", ["frequency_switch", "on_off", "indeterminate"])
def test_mode_change_is_atomic_and_reuses_detector(online, monkeypatch, suggestion):
    from ncu_salsa_rt4.observing_mode import ModeDetection, ModeSuggestion
    from rt4_online.ssddr import observing

    app, *_ = online
    client, headers = open_online(app)
    detection = ModeDetection(ModeSuggestion(suggestion), "test evidence", 2, (), False)
    monkeypatch.setitem(META, "mode_info", observing.decision("on-off", detection))
    monkeypatch.setitem(META, "observing_mode", "on-off")
    monkeypatch.setitem(META, "geometries", {key: {} for key in ("frequency-switch", "on-off")})
    state = prepare(client, headers).json["state"]
    state = action(client, headers, state, "LHC", "accept", pair="prepared.0")
    monkeypatch.setattr(observing, "detect_observing_mode", lambda *_: pytest.fail("redetected"))
    same = action(client, headers, state, "LHC", "observing_mode", mode="on-off")
    assert same["polarizations"]["LHC"]["order"] == ["prepared.0"]
    assert same["mode_info"]["conflict"] == (suggestion == "frequency_switch")
    request = dict(action="observing_mode", mode="frequency-switch")
    refused = call(client, headers, same, **request)
    assert refused.status_code == 409 and refused.json["kind"] == "discard_mode"
    with monkeypatch.context() as patch:
        patch.setattr(ssddr.ViewWorker, "run", lambda *_: 1)
        assert call(client, headers, same, discard=True, **request).status_code == 500
        assert call(client, headers, same, "open").json["state"] == same
    switched = action(client, headers, same, "LHC", "observing_mode", mode="frequency-switch", discard=True)
    assert switched["mode_info"]["conflict"] == (suggestion == "on_off")
    assert not switched["polarizations"]["LHC"]["order"]
    assert call(client, headers, same, discard=True, **request).status_code == 409
    auto = action(client, headers, switched, "LHC", "observing_mode", mode="auto")
    assert auto["mode_info"]["origin"] == ("fallback" if suggestion == "indeterminate" else "automatic")
    assert auto["observing_mode"] == ("on-off" if suggestion == "on_off" else "frequency-switch")
    from ncu_salsa_rt4.observing_mode import resolve_observing_mode
    for result in (same, switched, auto):
        info = result["mode_info"]
        expected = resolve_observing_mode(info["requested"], detection)
        assert (info["effective"], info["origin"], info["reason"], info["conflict"]) == (
            expected.effective, expected.origin, expected.reason, expected.conflict)


def test_detector_exception_is_not_a_fallback(monkeypatch):
    from rt4_online.ssddr import observing

    def broken(_):
        raise RuntimeError("detector error")

    monkeypatch.setattr(observing, "detect_observing_mode", broken)
    with pytest.raises(RuntimeError, match="detector error"):
        observing.prepare_modes(None, None, "auto")


@contextmanager
def preparation_cleanup(monkeypatch, *, fail=False):
    cleaning, resume = Event(), Event()
    runners = []

    class PausedCleanup(review_routes.TemporaryDirectory):
        def __exit__(self, *args):
            if not (Path(self.name) / "tuning.json").exists():
                return super().__exit__(*args)
            runners.append(current_thread())
            cleaning.set()
            assert resume.wait(5)
            super().__exit__(*args)
            if fail:
                raise OSError(13, "injected cleanup failure", self.name)

    with monkeypatch.context() as patch:
        patch.setattr(review_routes, "TemporaryDirectory", PausedCleanup)
        try:
            yield cleaning
        finally:
            resume.set()
            for runner in runners:
                runner.join(5)
                assert not runner.is_alive()
    assert len(runners) == 1


@pytest.mark.parametrize("operation", ["accept", "preview", "export"])
def test_ready_during_preparation_cleanup(online, monkeypatch, operation):
    app, *_ = online
    client, headers = open_online(app)
    neighbor = calibrated_entry(client, headers) if operation == "export" else None
    with preparation_cleanup(monkeypatch) as cleaning:
        entry = checked(add(client, headers), "entry")
        checked(call(client, headers, entry, "open"), "entry", 202)
        assert cleaning.wait(5)
        response = client.get(f"/review/{entry['id']}/open", headers=headers)
        state = checked(response, "state")
        assert state["job"]["status"] == "ready"
        if neighbor:
            url = export_url(client, headers, neighbor)
            download = client.get(url)
            assert download.status_code == 200 and download.data == b"mock FITS"
        elif operation == "preview":
            result = call(client, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0")
            assert checked(result, "state") == state
        else:
            accepted = action(client, headers, state, "LHC", "accept", pair="prepared.0")
            assert accepted["polarizations"]["LHC"]["order"] == ["prepared.0"]
            rejected = action(client, headers, accepted, "LHC", "reject", pair="prepared.0")
            assert not rejected["polarizations"]["LHC"]["order"]
            assert not checked(call(client, headers, rejected, "reset"), "entry")["prepared"]


def test_ready_after_cleanup_error(online, monkeypatch, caplog):
    app, root, *_ = online
    client, headers = open_online(app)
    with preparation_cleanup(monkeypatch, fail=True) as cleaning:
        entry = checked(add(client, headers), "entry")
        checked(call(client, headers, entry, "open"), "entry", 202)
        url = f"/review/{entry['id']}/open"
        assert cleaning.wait(5)
        before = client.get(url, headers=headers)
        state = checked(before, "state")
        assert state["job"]["status"] == "ready" and state["prepared"]
    after = client.get(url, headers=headers)
    assert checked(after, "state") == state
    assert after.json == before.json and str(root) not in after.text
    assert "preparation cleanup" in caplog.text and "injected cleanup failure" in caplog.text
    result = call(client, headers, state, "preview", pol="LHC", view="scan", pair="prepared.0")
    assert checked(result, "state") == state
    assert prepare(client, headers).json["state"]["id"] != state["id"]


@pytest.mark.parametrize("failure", ["worker", "exception", "publication"])
@pytest.mark.parametrize("cleanup_error", [False, True])
def test_preparation_failure_survives_cleanup(online, monkeypatch, caplog, failure, cleanup_error):
    from rt4_online.ssddr.workspace_storage import Review

    app, root, *_ = online
    client, headers = open_online(app)
    diagnostic = "Invalid preparation input"

    def reject(directory, *args, **kwargs):
        if failure == "exception":
            raise review_routes.ReviewError(diagnostic)
        (directory / "error.txt").write_text(diagnostic)
        return 2

    def fail_publication(self, workspace):
        raise OSError("injected publication failure")

    if failure == "publication":
        monkeypatch.setattr(Review, "update", fail_publication)
    else:
        monkeypatch.setattr(review_routes, "run_worker", reject)
    with preparation_cleanup(monkeypatch, fail=cleanup_error) as cleaning:
        entry = checked(add(client, headers), "entry")
        checked(call(client, headers, entry, "open"), "entry", 202)
        assert cleaning.wait(5)
    response = client.get(f"/review/{entry['id']}/open", headers=headers)
    publication = failure == "publication"
    failed = checked(response, "entry", 500 if publication else 422)
    assert not failed["prepared"] and failed["job"]["status"] == "failed"
    assert str(root) not in response.text and "injected" not in response.text
    if publication:
        assert "injected publication failure" in caplog.text
        assert "Could not prepare" in response.json["error"]
    else:
        assert response.json["error"] == diagnostic
    assert ("preparation cleanup" in caplog.text) == cleanup_error


@pytest.fixture
def background_acquisitions(monkeypatch):
    acquisitions = []
    lock = ssddr.Lock

    class Slot:
        def __init__(self):
            self.lock = lock()

        def acquire(self, *args, **kwargs):
            result = self.lock.acquire(*args, **kwargs)
            if result and current_thread().name.startswith("ssddr-reductions-"):
                acquisitions.append(current_thread())
            return result

        def release(self):
            self.lock.release()

        def locked(self):
            return self.lock.locked()

    monkeypatch.setattr(ssddr, "Lock", Slot)
    return acquisitions


def test_empty_queue_does_not_reacquire_slot(background_acquisitions, online):
    app, *_ = online
    client, headers = open_online(app)
    prepare(client, headers)
    runner = background_acquisitions[0]
    runner.join(5)
    assert not runner.is_alive()
    assert background_acquisitions == [runner]


def test_busy_during_real_preparation_then_worker_failure_and_recovery(online, monkeypatch):
    app, *_ = online
    client, headers = open_online(app)
    state = prepare(client, headers).json["state"]
    other, token = open_online(app)
    entry = checked(add(other, token), "entry")
    running, resume = Event(), Event()

    def fail(*args, **kwargs):
        running.set()
        assert resume.wait(5)
        raise RuntimeError("controlled preparation failure")

    with monkeypatch.context() as patch:
        patch.setattr(review_routes, "run_worker", fail)
        checked(call(other, token, entry, "open"), "entry", 202)
        try:
            assert running.wait(5)
            response = call(client, headers, state, action="accept", pol="LHC", pair="prepared.0")
            checked(response, "error", 409, kind="busy")
            assert checked(call(client, headers, state, "open"), "state") == state
        finally:
            resume.set()
        failure = wait_start(other, token, entry, expected="entry", status=500)
        assert failure.json["entry"]["job"]["status"] == "failed"
        assert "Could not prepare" in failure.json["error"]
    accepted = action(client, headers, state, "LHC", "accept", pair="prepared.0")
    assert accepted["revision"] == state["revision"] + 1
    checked(call(client, headers, state, action="accept", pol="LHC", pair="prepared.0"), "state", 409, kind="stale")
    checked(call(other, token, entry, "open"), "entry", 202)
    fresh = wait_start(other, token, entry).json["state"]
    checked(call(other, token, fresh, "export"), "error", 422)
