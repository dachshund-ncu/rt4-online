"""All commits, interrupted publications and repairs use disposable trees."""

from hashlib import sha256
import os
from shutil import copyfile
from threading import Event, Thread

import pytest

from rt4_simple_fits_viewer import archive_live, archive_write, create_app
from rt4_simple_fits_viewer.archive_live import refresh
from rt4_simple_fits_viewer.datasets import ViewerError
from rt4_simple_fits_viewer.archive_pilot import dataset_id
from test_archive import open_request
from test_archive_live import KEY, document, tree
from test_viewer import SAMPLES, amended, dataset_url, mutation, upload


def operator(tree, **overrides):
    root, index, band = tree
    return create_app(config=dict({
        "TESTING": True, "ARCHIVE_ROOT": root, "ARCHIVE_INDEX": index, "ARCHIVE_ENABLE_ALL": True,
        "INTEGRATED": True, "ARCHIVE_ALLOW_FLAG_WRITES": True, "ARCHIVE_FLAG_WRITE_CIDRS": "127.0.0.1/32",
        "SSDDR_CALIBRATION_REFRESH": False, "SSDDR_WORKSPACE_DIR": index.parent / "work",
        "SSDDR_CALIBRATION_CACHE_DIR": index.parent / "cache",
    }, **overrides))


class Session:
    def __init__(self, app, key=KEY):
        self.client = app.test_client()
        self.client.get("/")
        assert open_request(self.client, key).status_code == 200
        with self.client.session_transaction() as state:
            self.token = state["csrf"]
            self.owner = state["workspace"]
        active = app.extensions["workspaces"].current(self.owner, None)
        self.url = f"/api/datasets/{active.dataset.id}/revisions/{active.revision}"
        self.dataset = active.dataset
        self.ids = active.flags.original.observation_ids

    def flags(self):
        return self.client.get(self.url + "/archive-flags").json

    def post(self, path="", *, headers=None, remote="127.0.0.1", **changes):
        data = dict(csrf=self.token, revision=self.url.split("/")[-1])
        return self.client.post(self.url + "/archive-flags" + path, data={**data, **changes}, headers=headers,
                                environ_overrides={"REMOTE_ADDR": remote})

    def edit(self, *indices):
        response = self.post(excluded=[self.ids[i] for i in indices])
        assert response.status_code == 200, response.text
        self.url = response.json["dataset_url"]

    def apply(self, **kw):
        return self.post("/apply", confirm="apply", **kw)


def test_shared_and_stale(tree, monkeypatch):
    root, index, band = tree
    sidecar = band / "flagged_obs.dat"
    other = dataset_id("Other", "CH3OH 6668")
    amended(band, name="other.fits", OBJECT="Other")
    amended(band, name="other2.fits", OBJECT="Other")
    original = b"# keep this\r\n\npath/a.fits\r\na.fits\nother.fits\r\n unmatched "
    sidecar.write_bytes(original)
    refresh(root, index)
    before = {p: p.read_bytes() for p in root.rglob("*.fits")}
    app = operator(tree)
    first, second, unrelated = Session(app), Session(app), Session(app, other)
    assert first.flags()["writable"]
    assert first.post(selected=first.ids[1]).status_code == 422
    assert first.post(selected=first.ids[0]).status_code == 404
    first.edit(1)
    second.edit()
    assert sidecar.read_bytes() == original
    active = app.extensions["workspaces"].current(first.owner, None)
    assert active.flags.original.spectrum(first.ids[1]) is first.dataset.spectrum(first.ids[1])
    assert first.flags()["added"] == first.flags()["restored"] == 1
    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "scan", lambda *args: pytest.fail("full scan"))
        response = first.apply()
        assert response.status_code == 200, response.text
    assert first.flags()["added"] == first.flags()["restored"] == 0
    assert sidecar.read_bytes() == b"# keep this\r\n\nother.fits\r\n unmatched \nb.fits\n"
    assert second.apply().status_code == 409 and second.flags()["restored"] == 1
    assert unrelated.flags()["count"] == 1
    assert [row["filename"] for row in Session(app).flags()["observations"] if row["archived"]] == ["b.fits"]
    assert Session(app, other).flags()["count"] == 1
    for key in (KEY, other):
        assert document(index, "datasets/" + key)["flag_file"]["sha256"] == sha256(sidecar.read_bytes()).hexdigest()
    first.edit()
    assert first.apply().status_code == 200
    assert Session(app).flags()["count"] == 0
    assert refresh(root, index)["scanned"] == 0
    assert Session(app, other).flags()["count"] == 1
    assert before == {p: p.read_bytes() for p in before}


def test_authorization_and_revision(tree):
    root, index, band = tree
    with pytest.raises(ValueError, match="CIDR"):
        operator(tree, ARCHIVE_FLAG_WRITE_CIDRS=None)
    readonly = Session(operator(tree, ARCHIVE_ALLOW_FLAG_WRITES=False))
    readonly.edit()
    assert not readonly.flags()["writable"] and readonly.apply().status_code == 403
    app = operator(tree)
    user = Session(app)
    user.edit()
    assert user.apply(remote="127.0.0.2", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
    assert user.apply(headers={"Origin": "http://example.org"}).status_code == 403
    assert user.apply(csrf="wrong").status_code == 403
    assert user.apply(revision="wrong").status_code == 409
    assert user.post("/apply").status_code == 400
    assert user.apply(path_override="/tmp/elsewhere").status_code == 400
    assert Session(app).client.post(user.url + "/archive-flags/apply").status_code == 404
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"


@pytest.mark.parametrize("change", ["flags", "new", "replace", "link", "folder"])
def test_changed_inputs(tree, change):
    root, index, band = tree
    user = Session(operator(tree))
    user.edit()
    flags = band / "flagged_obs.dat"
    if change == "flags":
        flags.write_text("b.fits\n")
    elif change == "new":
        copyfile(SAMPLES[0], band / "new.fits")
    elif change == "replace":
        copyfile(SAMPLES[1], band / "a.fits")
    elif change == "link":
        flags.symlink_to(flags.rename(index.parent / "outside"))
    else:
        band.symlink_to(band.rename(index.parent / "outside"))
    before = flags.read_bytes(), index.read_bytes()
    assert user.apply().status_code in (403, 409, 503)
    assert before == (flags.read_bytes(), index.read_bytes())


def test_duplicate_nested_names(tree):
    root, index, band = tree
    nested = band / "night"
    nested.mkdir()
    copyfile(band / "a.fits", nested / "a.fits")
    refresh(root, index)
    app = operator(tree)
    user = Session(app)
    user.edit(0)
    response = user.apply()
    assert response.status_code == 409 and "Ambiguous basename" in response.text
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    user.edit()
    assert user.apply().status_code == 200
    assert Session(app).flags()["count"] == 0


@pytest.mark.parametrize("failure", ["sidecar", "index", "crash", "committed"])
def test_recovery(tree, monkeypatch, failure):
    root, index, band = tree
    sidecar = band / "flagged_obs.dat"
    if failure == "crash":
        sidecar.unlink()
        refresh(root, index)
    user = Session(operator(tree))
    user.edit(1)
    original = index.read_bytes()
    rename = os.replace

    def interrupted(src, dst, **kw):
        if failure == "sidecar" and dst == sidecar.name:
            raise OSError("permission denied")
        if dst == index:
            if failure == "index":
                raise OSError("disk full")
            if failure == "committed":
                rename(src, dst, **kw)
            raise KeyboardInterrupt
        return rename(src, dst, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupted)
        if failure in ("crash", "committed"):
            with pytest.raises(KeyboardInterrupt):
                user.apply()
            assert archive_write.journal_path(index).is_file()
        else:
            assert user.apply().status_code == 503
            assert user.flags()["added"] == 1
    reopened = Session(operator(tree))
    if failure == "committed":
        assert sidecar.read_bytes() == b"b.fits\n" and reopened.flags()["count"] == 1
    else:
        assert index.read_bytes() == original
        if failure == "crash":
            assert not sidecar.exists() and reopened.flags()["count"] == 0
        else:
            assert sidecar.read_bytes() == b"a.fits\n"
    assert not archive_write.journal_path(index).exists()


def test_refresh_lock(tree, monkeypatch):
    root, index, band = tree
    user = Session(operator(tree))
    user.edit()
    started, release = Event(), Event()
    scan = archive_live.scan

    def paused(*args):
        started.set()
        assert release.wait(10)
        return scan(*args)

    monkeypatch.setattr(archive_live, "scan", paused)
    worker = Thread(target=refresh, args=(root, index))
    worker.start()
    try:
        assert started.wait(10)
        assert user.apply().json["error"]["code"] == "archive_busy"
    finally:
        release.set()
        worker.join()
    assert user.apply().status_code == 200
    assert Session(operator(tree)).flags()["count"] == 0

def test_read_only_file(tree):
    root, index, band = tree
    user = Session(operator(tree))
    user.edit()
    sidecar = band / "flagged_obs.dat"
    sidecar.chmod(0o444)
    assert not user.flags()["writable"]
    assert user.apply().status_code == 403
    assert sidecar.read_bytes() == b"a.fits\n"


def test_create_nested_and_restore_unterminated_record(tree):
    root, index, band = tree
    (band / "flagged_obs.dat").unlink()
    sub = band / "run"
    sub.mkdir()
    for path in band.glob("*.fits"):
        path.rename(sub / path.name)
    refresh(root, index)
    app = operator(tree)
    user = Session(app)
    user.edit(1)
    assert user.apply().status_code == 200
    flags = sub / "flagged_obs.dat"
    assert flags.read_bytes() == b"b.fits\n" and not (band / flags.name).exists()
    flags.write_bytes(b"# keep\r\n\r\npath/b.fits")
    refresh(root, index)
    user = Session(app)
    user.edit()
    assert user.apply().status_code == 200
    assert flags.read_bytes() == b"# keep\r\n\r\n"

def test_upload_session_flags():
    client = create_app().test_client()
    client.get("/")
    assert upload(client, *SAMPLES[:2]).status_code == 303
    url = dataset_url(client)
    first, last = client.get(url).json["observations"]
    assert mutation(client, url + "/session-flags", selected=first["id"]).status_code == 200
    url = dataset_url(client)
    assert [r["id"] for r in client.get(url).json["observations"]] == [last["id"]]
    assert not client.get(url + "/session-flags").json["writable"]
    assert mutation(client, url + "/archive-flags/apply", confirm="apply").status_code == 403
    assert mutation(client, url + "/session-flags").status_code == 200
    assert len(client.get(dataset_url(client)).json["observations"]) == 2


def test_other_dataset_with_same_basename_cannot_be_flagged(tree):
    root, index, band = tree
    sub = band / "run"
    sub.mkdir()
    amended(sub, name="b.fits", OBJECT="Other")
    refresh(root, index)
    app = operator(tree)
    user = Session(app)
    user.edit(1)
    assert user.apply().status_code == 409
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    assert Session(app, dataset_id("Other", "CH3OH 6668")).flags()["count"] == 0


def test_same_workspace_cannot_replace_during_commit(tree, monkeypatch):
    app = operator(tree)
    user = Session(app)
    user.edit()
    before = app.extensions["workspaces"].current(user.owner, None)
    atomic = archive_write.atomic_bytes

    def compete(*args):
        with pytest.raises(ViewerError, match="workspace"):
            app.extensions["workspaces"].replace(user.owner, before.revision, None, ttl=None, capacity=None)
        return atomic(*args)

    monkeypatch.setattr(archive_write, "atomic_bytes", compete)
    assert user.apply().status_code == 200
    after = app.extensions["workspaces"].current(user.owner, None)
    assert after.dataset is before.dataset and after.revision == before.revision
    assert after.flags.archived == after.flags.excluded
