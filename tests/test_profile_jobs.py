"""Exercise active HTTP requests without sleeping or depending on transport timing."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from rt4_online import create_app
from rt4_online.api import profile_intervals as api
from test_analysis import bounds, manifest
from test_periodicity import session_headers
from test_viewer import SAMPLES, mutation, upload


@pytest.mark.parametrize("reason", ["cancel", "close", "replace", "disconnect", "error"])
def test_profile_job(monkeypatch, reason):
    app = create_app(SAMPLES, {"TESTING": True, "SCIENCE_CONCURRENCY": 1})
    owner, other = app.test_client(), app.test_client()
    a, b = manifest(owner), manifest(other)
    url = a["integration_url"]
    key = "a" * 32
    options = dict(velocity_min=-8., velocity_max=3., profile="I", interval="fwhm",
                   method="observed_perturbation_v1", draws=1000, seed=69, level=.6827,
                   integration_model="auto", job=key)
    query = dict(options, **bounds(a, 0, 2))
    remote = dict(options, **bounds(b, 0, 2))
    original = api.profile_uncertainty
    entered, release, disconnect = Event(), Event(), Event()
    headers = session_headers(owner)
    with owner.session_transaction() as state:
        revision = app.extensions["workspaces"].current(state["workspace"], None)

    def hold(*args, **kwargs):
        progress = kwargs["progress"]

        def pause(done, total):
            if done and not entered.is_set():
                entered.set()
                assert release.wait(10)
                if reason == "error":
                    raise RuntimeError("controlled error")
            return progress(done, total)

        return original(*args, **dict(kwargs, progress=pause))

    assert owner.get(url, query_string=dict(query, job="bad")).status_code == 400
    monkeypatch.setattr(api, "profile_uncertainty", hold)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(owner.get, url, query_string=query,
                             environ_overrides={"waitress.client_disconnected": disconnect.is_set})
        try:
            assert entered.wait(10)
            assert other.get(b["integration_url"], query_string=remote).status_code == 503
            assert owner.delete(url + "/" + key).status_code == 403
            assert other.delete(url + "/" + key, headers=session_headers(other)).status_code == 404
            assert owner.delete(url + "/" + "f"*32, headers=headers).status_code == 204
            assert not revision.profile_jobs.active[key].is_set()
            if reason == "cancel":
                assert owner.delete(url + "/" + key, headers=headers).status_code == 204
            elif reason == "disconnect":
                disconnect.set()
            elif reason == "replace":
                assert upload(owner, *SAMPLES[:2]).status_code in (200, 302, 303)
            elif reason == "close":
                assert mutation(owner, "/close_dataset").status_code in (200, 302, 303)
        finally:
            release.set()
        if reason == "error":
            with pytest.raises(RuntimeError, match="controlled"):
                future.result()
        else:
            assert future.result().json["error"]["code"] == "interval_cancelled"
    assert not revision.profile_jobs.active and not app.extensions["resources"].active
    with other.get(b["integration_url"], query_string=remote) as response:
        assert response.status_code == 200 and response.data.startswith(b"RT4B")
    assert not app.extensions["resources"].active
