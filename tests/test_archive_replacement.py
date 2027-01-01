"""Version retention, admission and interrupted publication on disposable archives."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from shutil import copyfile
from threading import Event
from types import SimpleNamespace

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
import pytest

from rt4_online import archive_replacement as replacement, archive_live, pilot
from rt4_online.archive import ArchiveConfigError
from rt4_online.archive_import import pending_path
from science_response import read_science
from test_archive import open_request
from test_archive_import import Client
from test_archive_live import KEY, document, tree
from test_archive_write import pilot_app
from test_viewer import SAMPLES, amended


@pytest.fixture
def app(tree):
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=True)
    yield app
    app.extensions["imports"].close()


def change(tmp_path, i=0, *, sample=False, number=1):
    path = tmp_path / f"revised-{i}-{number}.fits"
    with fits.open(SAMPLES[i]) as hdus:
        hdus[0].header["VERSION"] = f"reduction {number}"
        if sample:
            hdus[1].data["Pol 1"][555] += 10
        hdus.writeto(path)
    return path


def test_mixed(tree, tmp_path, app):
    root, index, band = tree
    user = Client(app)
    assert open_request(user.client, KEY).status_code == 200
    with user.client.session_transaction() as state:
        owner = state["workspace"]
    active = app.extensions["workspaces"].current(owner, None)
    url = f"/api/datasets/{active.dataset.id}/revisions/{active.revision}"
    original = user.client.get(url).json
    spectrum = next(row["spectrum_url"] for row in original["observations"] if row["filename"] == "b.fits")
    prior = read_science(user.client, spectrum)["amplitude"]["I"]
    incoming = [change(tmp_path), change(tmp_path, 1, sample=True)]
    a = user.add(incoming[0], "a.fits")
    b = user.add(incoming[1])
    c = user.add(SAMPLES[2], "c.fits")
    d = user.add(SAMPLES[0], "same.fits")
    rows = user.review()
    assert [r["status"] for r in rows] == [replacement.AVAILABLE]*2 + ["Ready", "Duplicate"], rows
    assert rows[0]["flagged"] and not rows[1]["flagged"] and rows[1]["renamed"]
    assert rows[0]["spectral_match"] and not rows[1]["spectral_match"]
    for row in rows[:2]:
        comparison = user.client.get(user.url + "/files/" + row["id"], headers=user.headers).json["comparison"]
        assert (comparison["existing"]["samples_sha256"] ==
                comparison["incoming"]["samples_sha256"]) == row["spectral_match"]
    assert user.confirm(a).status_code == user.confirm(c, confirm="replace").status_code == 422
    assert user.confirm(d, confirm="replace").status_code == 422
    assert not (tmp_path / "index.zip.versions").exists()
    assert user.confirm(a, confirm="replace", flags={}).status_code == 400
    result = user.confirm(a, b, confirm="replace")
    assert result.status_code == 200 and result.json["remaining"], result.text
    assert user.client.get(url).json == original
    assert read_science(user.client, spectrum)["amplitude"]["I"] == prior
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    assert not (band / incoming[1].name).exists()
    folder = tmp_path / "index.zip.versions" / user.revision
    manifest = json.loads((folder / "manifest.json").read_bytes())
    for i, record in enumerate(manifest["observations"]):
        raw = (folder / record["backup"]).read_bytes()
        assert raw == SAMPLES[i].read_bytes() and record["previous"]["sha256"] == sha256(raw).hexdigest()
        assert record["new"]["sha256"] == sha256(incoming[i].read_bytes()).hexdigest()
        assert (root / record["destination"]).read_bytes() == incoming[i].read_bytes()
    assert document(index)["stats"]["scanned"] == 2
    new = Client(app)
    assert open_request(new.client, KEY).status_code == 200
    with new.client.session_transaction() as state:
        revision = app.extensions["workspaces"].current(state["workspace"], None)
    assert [m.sha256 for m in revision.flags.source.members] == [sha256(p.read_bytes()).hexdigest() for p in incoming]
    assert len(revision.flags.archived) == 1
    reopened = new.client.get(f"/api/datasets/{revision.dataset.id}/revisions/{revision.revision}").json
    updated = next(row["spectrum_url"] for row in reopened["observations"] if row["filename"] == "b.fits")
    current = read_science(new.client, updated)["amplitude"]["I"]
    assert current != prior
    assert current == FitsSpectrum(str(incoming[1])).i_tab.tolist()
    assert [row["status"] for row in user.review()] == ["Ready", "Duplicate"]
    assert user.confirm(c).status_code == 200
    assert not archive_live.refresh(root, index)["published"]
    assert document(index)["stats"]["fits_files"] == 3


def test_permission(tree, tmp_path):
    with pytest.raises(ArchiveConfigError):
        pilot_app(tree, ARCHIVE_ALLOW_REPLACEMENTS=True)
    with pytest.raises(ValueError):
        pilot.listener_for(dict(pilot.DEFAULTS, RT4_ARCHIVE_ALLOW_REPLACEMENTS="1"))
    with pytest.raises(ValueError):
        pilot.listener_for(dict(pilot.DEFAULTS, RT4_ARCHIVE_ALLOW_REPLACEMENTS="true", RT4_ARCHIVE_ALLOW_UPLOADS="1"))
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True)
    try:
        user = Client(app)
        key = user.add(change(tmp_path), "a.fits")
        assert user.review()[0]["status"] == "Filename conflict"
        assert user.confirm(key, confirm="replace").status_code == 403
        assert "Replace all matching" not in user.page.text
        assert not (tmp_path / "index.zip.versions").exists()
    finally:
        app.extensions["imports"].close()


def test_repeated_replacement_and_original_sidecar(tree, tmp_path, app):
    root, index, band = tree
    raw = b"# untouched\r\n/old/a.fits\r\n\r\na.fits\nmissing.fits\n"
    sidecar = band / "flagged_obs.dat"
    sidecar.write_bytes(raw)
    archive_live.refresh(root, index)
    before = sidecar.stat()
    originals = []
    for i in range(2):
        user = Client(app)
        target = band / "a.fits"
        originals.append(target.read_bytes())
        key = user.add(change(tmp_path, number=i))
        user.add(sidecar)
        assert user.review()[0]["flagged"]
        assert user.confirm(key, confirm="replace").status_code == 200
        assert sidecar.read_bytes() == raw and sidecar.stat().st_ctime_ns == before.st_ctime_ns
        assert not archive_live.refresh(root, index)["published"]
    assert sorted(p.read_bytes() for p in tmp_path.glob("index.zip.versions/*/*.fits")) == sorted(originals)


def test_ties_collisions_and_invalid(tree, tmp_path, app):
    root, index, band = tree
    user = Client(app)
    a = user.add(change(tmp_path), "a.fits")
    b = user.add(change(tmp_path, number=2), "other.fits")
    assert [r["status"] for r in user.review()] == ["Ambiguous"] * 2
    assert user.confirm(a, confirm="replace").status_code == 422
    user.remove("/files/" + b)
    copyfile(SAMPLES[0], band / "tied.fits")
    archive_live.refresh(root, index)
    user.add(SAMPLES[3], "b.fits")
    user.add(amended(tmp_path, RESTFRQ=1))
    assert [r["status"] for r in user.review()] == ["Ambiguous", "Filename conflict", "Invalid"]
    assert user.confirm(a, confirm="replace").status_code == 422
    assert not (tmp_path / "index.zip.versions").exists()


@pytest.mark.parametrize("failure", ["external", "staging", "symlink", "generation", "space", "backup", "index"])
def test_failed_preflight_or_publication(tree, tmp_path, app, failure, monkeypatch):
    root, index, band = tree
    user = Client(app)
    a = user.add(change(tmp_path), "a.fits")
    b = user.add(change(tmp_path, 1), "b.fits")
    user.review()
    target = band / "b.fits"
    expected = 409

    def fail(*args):
        raise OSError("storage failure")

    if failure == "external":
        target.write_bytes(SAMPLES[4].read_bytes())
    elif failure == "staging":
        path = app.extensions["imports"].root / user.url.split("/")[-1] / b / "b.fits"
        path.write_bytes(SAMPLES[4].read_bytes())
    elif failure == "symlink":
        target.unlink()
        target.symlink_to(copyfile(SAMPLES[1], tmp_path / "outside.fits"))
    elif failure == "generation":
        copyfile(SAMPLES[4], band / "extra.fits")
        archive_live.refresh(root, index)
    elif failure == "space":
        monkeypatch.setattr(replacement, "disk_usage", lambda _: SimpleNamespace(free=0))
        expected = 503
    elif failure == "backup":
        original = replacement.backup

        def partial(*args):
            if args[3]["id"] == b:
                fail()
            return original(*args)

        monkeypatch.setattr(replacement, "backup", partial)
        expected = 503
    else:
        monkeypatch.setattr(archive_live, "publish", fail)
        expected = 503
    before = index.read_bytes(), (band / "a.fits").read_bytes(), target.read_bytes()
    response = user.confirm(a, b, confirm="replace")
    assert response.status_code == expected, response.text
    assert (index.read_bytes(), (band / "a.fits").read_bytes(), target.read_bytes()) == before
    assert not pending_path(index).exists()


@pytest.mark.parametrize("committed", [True, False])
def test_interrupted_recovery(tree, tmp_path, app, monkeypatch, committed):
    root, index, band = tree
    user = Client(app)
    files = [change(tmp_path, i) for i in range(2)]
    ids = [user.add(path) for path in files]
    user.review()
    original_index = index.read_bytes()
    original_flags = (band / "flagged_obs.dat").read_bytes()
    install = replacement.install

    class Interrupted(BaseException):
        pass

    def interrupt(*args):
        if not committed:
            install(*args)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(replacement, "complete" if committed else "install", interrupt)
        with pytest.raises(Interrupted):
            user.confirm(*ids, confirm="replace")
    assert pending_path(index).exists()
    assert (index.read_bytes() == original_index) != committed
    assert (band / "a.fits").read_bytes() == files[0].read_bytes()
    assert (band / "b.fits").read_bytes() == (files if committed else SAMPLES)[1].read_bytes()
    assert app.test_client().get("/").status_code == 200
    assert not pending_path(index).exists()
    for i, name in enumerate(("a.fits", "b.fits")):
        assert (band / name).read_bytes() == (files if committed else SAMPLES)[i].read_bytes()
    outcome, = tmp_path.glob("index.zip.versions/*/outcome.json")
    assert json.loads(outcome.read_bytes())["outcome"] == ("committed" if committed else "rolled_back")
    assert (band / "flagged_obs.dat").read_bytes() == original_flags
    assert sorted(p.read_bytes() for p in outcome.parent.glob("*.fits")) == sorted(p.read_bytes() for p in SAMPLES[:2])
    archive_live.refresh(root, index)
    assert document(index)["stats"]["fits_files"] == 2


def test_concurrent_writers(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    users = [Client(app), Client(app)]
    ids = [user.add(change(tmp_path, number=i)) for i, user in enumerate(users)]
    for user in users:
        user.review()
    entered, resume = Event(), Event()
    backup = replacement.backup

    def wait(*args):
        entered.set()
        assert resume.wait(10)
        return backup(*args)

    monkeypatch.setattr(replacement, "backup", wait)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(users[0].confirm, ids[0], confirm="replace")
        try:
            assert entered.wait(10)
            with pytest.raises(BlockingIOError):
                archive_live.refresh(root, index)
            assert users[1].confirm(ids[1], confirm="replace").status_code == 409
        finally:
            resume.set()
        assert first.result().status_code == 200
    assert users[1].confirm(ids[1], confirm="replace").status_code == 409
    assert len(list(tmp_path.glob("index.zip.versions/*/*.fits"))) == 1


def test_mixed_additions_first(tree, tmp_path, app):
    user = Client(app)
    a = user.add(change(tmp_path), "a.fits")
    c = user.add(SAMPLES[2], "c.fits")
    assert [r["status"] for r in user.review()] == [replacement.AVAILABLE, "Ready"]
    assert user.confirm(c).json["remaining"]
    assert (tree[2] / "a.fits").read_bytes() == SAMPLES[0].read_bytes()
    assert user.confirm(a, confirm="replace").status_code == 409
    assert user.review()[0]["id"] == a
    assert user.confirm(a, confirm="replace").status_code == 200


def test_recheck_registry_permissions_and_stale_flags(tree, tmp_path, app, monkeypatch):
    user = Client(app)
    a = user.add(change(tmp_path), "a.fits")
    user.review()
    with monkeypatch.context() as patch:
        patch.setitem(app.config, "ARCHIVE_ALLOW_UPLOADS", False)
        assert user.confirm(a, confirm="replace").status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(replacement, "load_registry", lambda: SimpleNamespace(digest="changed"))
        assert user.confirm(a, confirm="replace").status_code == 409
    user.review()
    (tree[2] / "flagged_obs.dat").write_bytes(b"b.fits\n")
    assert user.confirm(a, confirm="replace").status_code == 409
    assert (tree[2] / "a.fits").read_bytes() == SAMPLES[0].read_bytes()
    assert not (tmp_path / "index.zip.versions").exists()


@pytest.mark.parametrize("kind", ["readonly", "linked", "history_link"])
def test_destination_safety(tree, tmp_path, app, kind):
    user = Client(app)
    key = user.add(change(tmp_path), "a.fits")
    user.review()
    target = tree[2] / "a.fits"
    if kind == "readonly":
        target.chmod(0o400)
    elif kind == "linked":
        (tmp_path / "outside.fits").hardlink_to(target)
    else:
        away = tmp_path / "outside"
        away.mkdir()
        (tmp_path / "index.zip.versions").symlink_to(away)
    assert user.confirm(key, confirm="replace").status_code == (503 if kind == "history_link" else 409)
    assert target.read_bytes() == SAMPLES[0].read_bytes()
    if kind == "history_link":
        assert not list(away.iterdir())

@pytest.mark.parametrize("operation", ["import", "replace"])
def test_parallel_readers_keep_open_revision(tree, tmp_path, app, operation):
    from threading import Barrier

    archive = app.extensions["archive"]
    client = Client(app)
    assert open_request(client.client, KEY).status_code == 200
    with client.client.session_transaction() as state:
        owner = state["workspace"]
    original = app.extensions["workspaces"].current(owner, None)
    held = original.dataset._spectra[0].i_tab.copy()
    source = change(tmp_path, 1, sample=True) if operation == "replace" else SAMPLES[2]
    item = client.add(source)
    client.review()
    start = Barrier(5)
    done = Event()

    def signature():
        (view, _), version = archive.snapshot(versioned=True)
        return tuple(version), tuple(m.sha256 for m in view[KEY].members)

    first = signature()

    def reader():
        seen = {signature()}
        start.wait(timeout=10)
        while not done.wait(.001):
            seen.add(signature())
        seen.add(signature())
        return seen

    with ThreadPoolExecutor(max_workers=4) as pool:
        readers = [pool.submit(reader) for _ in range(4)]
        start.wait(timeout=10)
        try:
            assert client.confirm(item, confirm=operation).status_code == 200
        finally:
            done.set()
        last = signature()
        assert first != last and sha256(source.read_bytes()).hexdigest() in last[1]
        for future in readers:
            assert future.result() == {first, last}
    assert app.extensions["workspaces"].current(owner, None) is original
    assert original.dataset._spectra[0].i_tab.tobytes() == held.tobytes()


def test_controlled_rotation(tree, tmp_path, app):
    from rt4_online import archive_rotation
    from rt4_online.archive import ArchiveMemberError
    from rt4_online.datasets import ViewerError
    from test_rotation import operate
    def dataset_url(client):
        with client.session_transaction() as state:
            active = app.extensions["workspaces"].current(state["workspace"], None)
        return f"/api/datasets/{active.dataset.id}/revisions/{active.revision}"

    root, index, band = tree
    user = Client(app)
    assert open_request(user.client, KEY).status_code == 200
    url = dataset_url(user.client)
    result = operate(user.client, url, "rotate", channels=3, pol="LHC")
    assert result.status_code == 200, result.text
    url = result.json["dataset_url"]
    assert operate(user.client, url, "archive").status_code == 403
    with user.client.session_transaction() as state:
        active = app.extensions["workspaces"].current(state["workspace"], None)
    keys = active.dataset.observation_ids
    imports = app.extensions["imports"]
    for authorize in (None, lambda review: None):
        with pytest.raises(ViewerError):
            archive_rotation.publish(imports, active, keys, authorize=authorize)
    original = (band / "b.fits").read_bytes()

    def approve(review):
        assert review["count"] == 1 and review["revision"] == active.revision
        assert review["observations"][0]["offsets"] == {"LHC": 3}
        return "isolated-reviewer"

    result = archive_rotation.publish(imports, active, keys, authorize=approve)
    versions = tmp_path / "index.zip.versions" / result["transaction"]
    manifest = json.loads((versions / "manifest.json").read_bytes())
    assert manifest["rotation"]["actor"] == "isolated-reviewer"
    assert json.loads((versions / "outcome.json").read_bytes())["outcome"] == "committed"
    record, = manifest["observations"]
    assert record["id"] == keys[0] and record["previous"]["sha256"] == sha256(original).hexdigest()
    backup = versions / record["backup"]
    assert backup.read_bytes() == original
    new = (band / "b.fits").read_bytes()
    assert record["new"]["sha256"] == sha256(new).hexdigest() != sha256(original).hexdigest()
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    assert imports.catalogue.inventory().targets
    with pytest.raises(ArchiveMemberError):
        archive_rotation.publish(imports, active, keys, authorize=approve)
    assert (band / "b.fits").read_bytes() == new
    reopened = Client(app)
    assert open_request(reopened.client, KEY).status_code == 200
    manifest = reopened.client.get(dataset_url(reopened.client)).json
    assert not manifest["rotation"]["dirty"]
    spectrum = read_science(reopened.client, manifest["observations"][0]["spectrum_url"])
    assert spectrum["amplitude"]["LHC"] == FitsSpectrum(str(band / "b.fits")).lhc_tab.tolist()
    key = reopened.add(backup, "b.fits")
    reopened.review()
    assert reopened.confirm(key, confirm="replace").status_code == 200
    assert (band / "b.fits").read_bytes() == original


@pytest.mark.parametrize("failure", ["space", "interrupted"])
def test_rotation_batch_recovery(tree, tmp_path, app, failure, monkeypatch):
    from rt4_online import archive_rotation, rotation
    from rt4_online.datasets import ViewerError

    root, index, band = tree
    user = Client(app)
    assert open_request(user.client, KEY).status_code == 200
    with user.client.session_transaction() as state:
        active = app.extensions["workspaces"].current(state["workspace"], None)
    # Include the flagged row in this private operation without changing the sidecar.
    original = active.flags.original
    first, last = original.observation_ids
    dataset, keys = rotation.edit(original, dict(action="rotate", first=first, last=last, channels=-7, pol="both"))
    edited = SimpleNamespace(dataset=dataset, revision=active.revision)
    before = index.read_bytes(), (band / "a.fits").read_bytes(), (band / "b.fits").read_bytes()

    def publish():
        return archive_rotation.publish(app.extensions["imports"], edited, keys,
                                        authorize=lambda plan: "test" if plan["count"] == 2 else None)

    if failure == "space":
        monkeypatch.setattr(replacement, "disk_usage", lambda _: SimpleNamespace(free=0))
        with pytest.raises(ViewerError, match="Insufficient space"):
            publish()
    else:
        install = replacement.install

        class Interrupted(BaseException):
            pass

        def interrupt(*args):
            install(*args)
            raise Interrupted

        with monkeypatch.context() as patch:
            patch.setattr(replacement, "install", interrupt)
            with pytest.raises(Interrupted):
                publish()
        assert pending_path(index).exists()
        assert (band / "a.fits").read_bytes() != before[1]
        assert (band / "b.fits").read_bytes() == before[2]
        assert app.test_client().get("/").status_code == 200
        outcome, = tmp_path.glob("index.zip.versions/*/outcome.json")
        assert json.loads(outcome.read_bytes())["outcome"] == "rolled_back"
    assert not pending_path(index).exists()
    assert before == (index.read_bytes(), (band / "a.fits").read_bytes(), (band / "b.fits").read_bytes())
