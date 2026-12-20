"""All filesystem effects are confined to pytest's private disposable archives."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import logging
from shutil import copyfile
from threading import Event

from astropy.io import fits
import pytest

from rt4_simple_fits_viewer import (archive_import, archive_live, archive_staging, create_app, pilot)
from rt4_simple_fits_viewer.archive import ArchiveConfigError
from rt4_simple_fits_viewer.archive_live import refresh
from rt4_simple_fits_viewer.operations import events
from test_archive import open_request
from test_archive_live import KEY, config, document, tree
from test_archive_write import Session, pilot_app
from test_viewer import SAMPLES, amended


@pytest.fixture
def app(tree):
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_FLAG_WRITES=True)
    yield app
    app.extensions["imports"].close()


class Client:
    def __init__(self, app):
        self.client = app.test_client()
        self.page = self.client.get("/")
        with self.client.session_transaction() as state:
            self.token = state["csrf"]
        self.headers = {"X-CSRF-Token": self.token}
        result = self.client.post("/archive/imports", headers=self.headers)
        assert result.status_code == 200, result.text
        self.url = "/archive/imports/" + result.json["batch"]

    def send(self, path, name=None):
        return self.client.post(self.url + "/files", headers={**self.headers, "X-FITS-Name": name or path.name},
                                data=path.read_bytes(), content_type="application/octet-stream")

    def add(self, path, name=None):
        result = self.send(path, name)
        assert result.status_code == 200, result.text
        return result.json["id"]

    def review(self):
        result = self.client.get(self.url, headers=self.headers)
        assert result.status_code == 200, result.text
        self.revision = result.json["revision"]
        return result.json["rows"]

    def confirm(self, *ids, **kw):
        return self.client.post(self.url + "/confirm", headers=self.headers,
                                json=dict({"confirm": "import", "revision": self.revision, "selected": ids}, **kw))

    def remove(self, suffix=""):
        return self.client.delete(self.url + suffix, headers=self.headers)


def test_import_mixed_batch_and_unchanged_viewer(tree, app, tmp_path, caplog):
    root, index, band = tree
    user = Client(app)
    assert "Add observations" in user.page.text
    assert open_request(user.client, KEY).status_code == 200
    with user.client.session_transaction() as state:
        active = app.extensions["workspaces"].current(state["workspace"], None)
    url = f"/api/datasets/{active.dataset.id}/revisions/{active.revision}"
    manifest = user.client.get(url).json
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    caplog.set_level(logging.INFO, logger=events.name)
    one = user.add(SAMPLES[2], "new.fits")
    flagged = user.add(SAMPLES[0], "renamed.fits")
    user.add(SAMPLES[3], "a.fits")
    user.add(amended(tmp_path, OBJECT="other"))
    user.add(amended(tmp_path, "reduced.fits", CALIB=45))
    user.add(amended(tmp_path, "bad.fits", RESTFRQ=1))
    user.add(amended(tmp_path, "unknown.fits", MOLECULE="unknown"))
    text = tmp_path / "fake.fits"
    text.write_bytes(b"not fits")
    user.add(text)
    rows = {r["id"]: r for r in user.review()}
    assert [r["status"] for r in rows.values()] == [
        "Ready", "Duplicate", "Filename conflict", "Unassigned", "Possible re-reduction", "Invalid",
        "Requires review", "Invalid"]
    assert rows[one]["channels"] == 2048 and rows[one]["products"] == ["Pol 1", "Pol 2"]
    assert "a.fits" in str(rows[flagged]["reasons"])
    assert "polarization arrays" in str(list(rows.values())[4]["reasons"])
    assert user.confirm(one, flagged).status_code == 422
    assert user.confirm(one, confirm="yes").status_code == 400
    assert user.confirm(one, destination="/tmp").status_code == 400
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = user.confirm(one)
    assert result.status_code == 200 and result.json["committed"] == [one], result.text
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert (band / "new.fits").read_bytes() == SAMPLES[2].read_bytes()
    assert document(index)["stats"]["scanned"] == 1
    assert "3 indexed observations" in user.client.get("/").text
    assert user.client.get(url).json == manifest
    assert [row["filename"] for row in manifest["observations"]] == ["b.fits"]
    assert not list(app.extensions["imports"].root.iterdir())
    assert user.confirm(one).status_code == 404
    assert all(s in caplog.text for s in ("peer=127.0.0.1", KEY, "imported=1", "Duplicate", user.revision))
    assert user.token not in caplog.text and "not fits" not in caplog.text


def test_batch_symmetry_and_removal(app, tmp_path):
    user = Client(app)
    a = user.add(SAMPLES[2])
    b = user.add(SAMPLES[2], "copy.fits")
    c = user.add(SAMPLES[3], "same.fits")
    d = user.add(SAMPLES[4], "same.fits")
    assert [r["status"] for r in user.review()] == ["Duplicate"] * 2 + ["Filename conflict"] * 2
    assert user.remove("/files/" + a).status_code == 204
    assert user.remove("/files/" + c).status_code == 204
    assert user.confirm(b).status_code == 409
    assert all(r["status"] == "Ready" for r in user.review())
    assert user.confirm(b, d).status_code == 200


def test_equal_mjd_and_raw_edges(app, tmp_path, tree):
    root, index, band = tree
    copyfile(SAMPLES[0], band / "equal.fits")
    refresh(root, index)
    other = amended(band, "other.fits", OBJECT="distinct", **{"DATE-OBS": "2022-01-01", "TIME": "2022-01-01"})
    refresh(root, index)
    user = Client(app)
    new = user.add(amended(tmp_path, OBJECT="distinct"))
    with fits.open(SAMPLES[0]) as hdus:
        hdus[1].data["Pol 1"][0] += 1
        hdus[1].data["Pol 2"][0] -= 1
        hdus.writeto(tmp_path / "edge.fits")
    user.add(tmp_path / "edge.fits")
    first, edge = user.review()
    assert first["status"] == "Ready" and "polarization arrays" in str(first["reasons"])
    assert edge["status"] == "Possible re-reduction" and "polarization arrays" not in str(edge["reasons"])
    assert user.confirm(new).status_code == 200
    assert document(index)["datasets"][KEY]["observation_count"] == 3 and other.exists()


def test_sidecar_nested_shared_and_ambiguous(app, tmp_path, tree):
    root, index, band = tree
    nested = band / "run"
    nested.mkdir()
    for path in band.glob("*.fits"):
        path.rename(nested / path.name)
    (band / "flagged_obs.dat").write_text("a.fits\nelsewhere/new.fits\n")
    amended(band, "second.fits", OBJECT="second")
    rejected = amended(band, "rejected.fits", RESTFRQ=1)
    refresh(root, index)
    user = Client(app)
    user.add(SAMPLES[2], "new.fits")
    user.add(rejected, "alias.fits")
    first, second = user.review()
    assert first["status"] == "Requires review" and "flagged_obs.dat" in str(first["reasons"])
    assert first["destination"].endswith("run/new.fits") and second["status"] == "Duplicate"
    other = root / "1+2" / "m_band"
    other.mkdir(parents=True)
    copyfile(SAMPLES[3], other / "third.fits")
    refresh(root, index)
    assert user.review()[0]["status"] == "Ambiguous"


def test_competing_sessions(app, tree):
    first, second = Client(app), Client(app)
    keys = [user.add(SAMPLES[2], f"copy{i}.fits") for i, user in enumerate((first, second))]
    for user in first, second:
        assert user.review()[0]["status"] == "Ready"
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda pair: pair[0].confirm(pair[1]), zip((first, second), keys)))
    assert sorted(result.status_code for result in results) == [200, 409]
    loser = (first, second)[next(i for i, r in enumerate(results) if r.status_code == 409)]
    assert loser.review()[0]["status"] == "Duplicate"
    assert len(list(tree[2].glob("copy*.fits"))) == 1


def test_external_change_flag_commit_and_refresh_lease(app, tree):
    root, index, band = tree
    user = Client(app)
    key = user.add(SAMPLES[2])
    user.review()
    with archive_live.refresh_lock(index):
        assert user.confirm(key).status_code == 409
    flags = Session(app)
    flags.edit()
    assert flags.apply().status_code == 200
    assert user.confirm(key).status_code == 409
    user.review()
    copyfile(SAMPLES[2], band / "external.fits")
    assert user.confirm(key).status_code == 409
    assert not (band / SAMPLES[2].name).exists()
    assert user.review()[0]["status"] == "Duplicate"


@pytest.mark.parametrize("crash", [True, False])
def test_interrupt_after_link_and_recovery(tree, app, monkeypatch, crash):
    root, index, band = tree
    user = Client(app)
    keys = [user.add(p) for p in SAMPLES[2:]]
    user.review()
    monkeypatch.setattr(archive_import, "LINK_GROUP", 1)
    original = archive_import.link

    def interrupt(root, fd, record, committed):
        if committed:
            raise SystemExit if crash else OSError(28, "Disk full")
        original(root, fd, record, committed)

    monkeypatch.setattr(archive_import, "link", interrupt)
    if crash:
        with pytest.raises(SystemExit):
            user.confirm(*keys)
    else:
        response = user.confirm(*keys)
        assert response.status_code == 503
        assert [response.json[k] for k in ("committed", "failed", "pending")] == [[k] for k in keys]
    assert archive_import.pending_path(index).exists()
    if crash:
        assert not refresh(root, index)["published"]
    else:
        assert "3 indexed observations" in user.client.get("/").text
    assert not archive_import.pending_path(index).exists()
    assert (band / SAMPLES[2].name).read_bytes() == SAMPLES[2].read_bytes()
    assert not (band / SAMPLES[3].name).exists()
    assert document(index)["datasets"][KEY]["observation_count"] == 3


def test_isolation_cleanup_limits_and_expiry(tree, app, monkeypatch):
    user, other = Client(app), Client(app)
    service = app.extensions["imports"]
    for method, suffix in (("get", ""), ("delete", ""), ("post", "/files")):
        result = getattr(other.client, method)(user.url + suffix, headers=other.headers,
                                                data=b"abc", content_type="application/octet-stream")
        assert result.status_code == 404
    assert user.client.delete(user.url).status_code == 403
    assert user.client.get(user.url, headers=dict(user.headers, Origin="http://localhost:81")).status_code == 403
    assert user.client.get(user.url, headers=user.headers, environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    assert user.send(SAMPLES[2], "../bad.fits").status_code == 422
    key = user.add(SAMPLES[2])
    user.review()
    assert other.client.post(user.url + "/confirm", headers=other.headers, json=dict(
        revision=user.revision, selected=[key], confirm="import")).status_code == 404
    monkeypatch.setattr(service, "max_files", 1)
    assert user.send(SAMPLES[3]).status_code == 413
    assert user.remove().status_code == 204
    other.add(SAMPLES[2])
    monkeypatch.setattr(archive_staging, "RETENTION", 0)
    assert other.client.get(other.url, headers=other.headers).status_code == 404
    assert not list(service.root.iterdir()) and len(list(tree[2].glob("*.fits"))) == 2


def test_disabled_and_read_only(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    default = pilot_app(tree).test_client()
    assert default.post("/archive/imports").status_code == 404
    assert "Add observations" not in default.get("/").text
    with pytest.raises(ArchiveConfigError):
        create_app(config=dict(config(root, index), ARCHIVE_ALLOW_UPLOADS=True))
    monkeypatch.chdir(tmp_path)
    assert pilot.DEFAULTS["RT4_ARCHIVE_ALLOW_UPLOADS"] == "0"
    (tmp_path / "archive.conf").write_text("RT4_ARCHIVE_ALLOW_UPLOADS=1\n")
    assert pilot.configuration()["RT4_ARCHIVE_ALLOW_UPLOADS"] == "1"
    monkeypatch.setenv("RT4_ARCHIVE_ALLOW_UPLOADS", "yes")
    with pytest.raises(ValueError, match="ALLOW_UPLOADS"):
        pilot.listener_for(pilot.configuration())
    user = Client(app)
    key = user.add(SAMPLES[2])
    user.review()
    band.chmod(0o555)
    try:
        assert user.confirm(key).status_code == 409
        assert "Add observations" not in user.client.get("/").text
        assert user.client.post("/archive/imports", headers=user.headers).status_code == 403
    finally:
        band.chmod(0o755)


def test_publication_lock_excludes_flags_and_managed_refresh(app, tree, monkeypatch):
    root, index, band = tree
    user = Client(app)
    key = user.add(SAMPLES[2])
    user.review()
    flags = Session(app)
    flags.edit()
    entered, resume = Event(), Event()
    link = archive_import.link

    def wait_to_publish(*args):
        entered.set()
        assert resume.wait(10)
        link(*args)

    monkeypatch.setattr(archive_import, "link", wait_to_publish)
    with ThreadPoolExecutor(1) as pool:
        importing = pool.submit(user.confirm, key)
        try:
            assert entered.wait(10)
            assert flags.apply().status_code == 409
            with pytest.raises(BlockingIOError):
                pilot.update(root, index.parent, trigger="automatic", interval=1)
        finally:
            resume.set()
        assert importing.result().status_code == 200
    assert (band / "flagged_obs.dat").read_text() == "a.fits\n"


def test_failed_index_publication_is_recovered_before_startup(tree, app, monkeypatch):
    root, index, band = tree
    user = Client(app)
    incoming = SAMPLES[2]
    key = user.add(incoming)
    user.review()
    original = index.read_bytes()

    def full(*args):
        raise OSError(28, "Disk full")

    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "publish", full)
        result = user.confirm(key)
        assert result.status_code == 503 and result.json["committed"] == [key]
        assert result.json["failed"] == result.json["pending"] == []
        assert original == index.read_bytes() and archive_import.pending_path(index).exists()
        assert user.client.get("/").status_code == 503
    restarted = archive_live.LiveArchive(root, index, None, enable_all=True)
    assert len(restarted.snapshot()[0][KEY].members) == 3
    assert (band / incoming.name).read_bytes() == incoming.read_bytes()
    assert not archive_import.pending_path(index).exists()


def test_symlink_swap_and_late_name_collision(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    user = Client(app)
    key = user.add(SAMPLES[2], "safe.fits")
    user.review()
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    original = band.rename(band.with_name("original"))
    band.symlink_to(folder)
    assert user.confirm(key).status_code == 409
    assert not list(folder.iterdir())
    band.unlink()
    original.rename(band)
    user.review()
    link = archive_import.link

    def external(*args):
        copyfile(SAMPLES[4], band / "safe.fits")
        link(*args)

    monkeypatch.setattr(archive_import, "link", external)
    result = user.confirm(key)
    assert result.status_code == 503 and result.json["failed"] == [key]
    assert (band / "safe.fits").read_bytes() == SAMPLES[4].read_bytes()
    assert "3 indexed observations" in user.client.get("/").text


def test_transfer_failure_cancellation_limits_and_restart(tree, app, monkeypatch):
    user = Client(app)
    service = app.extensions["imports"]
    owner, batch = next(iter(service.batches.items()))
    args = owner, batch.path.name, "new.fits"
    with pytest.raises(archive_staging.ViewerError, match="Incomplete"):
        service.upload(*args, BytesIO(b"short"), 100)
    assert not batch.reserved and not batch.sizes and not list(batch.path.iterdir())
    for limit in ("FILE_BYTES", "GLOBAL_BYTES", "BATCH_BYTES"):
        with monkeypatch.context() as patch:
            patch.setattr(archive_staging, limit, 10)
            assert user.send(SAMPLES[2]).status_code in (413, 503)
    entered, resume = Event(), Event()
    original = archive_staging.validate

    def pause(*args):
        entered.set()
        assert resume.wait(10)
        return original(*args)

    monkeypatch.setattr(archive_staging, "validate", pause)
    raw = SAMPLES[2].read_bytes()
    with ThreadPoolExecutor(1) as pool:
        upload = pool.submit(service.upload, *args, BytesIO(raw), len(raw))
        try:
            assert entered.wait(10)
            batch.touched -= archive_staging.RETENTION + 1
            service.timer.cancel()
            service.expire()
            assert not batch.cancelled and batch.reserved == len(raw)
            assert user.remove().status_code == 204
        finally:
            resume.set()
        with pytest.raises(archive_staging.ViewerError, match="cancelled"):
            upload.result()
    assert not batch.path.exists()
    service.close()
    orphan = service.root / ("batch-" + "0" * 32)
    orphan.mkdir()
    (orphan / "partial.fits").write_bytes(raw)
    restarted = archive_staging.Imports(service.archive, service.resources)
    try:
        assert not orphan.exists()
    finally:
        restarted.close()


def test_compressed_preservation_and_size_guard(tree, app, tmp_path):
    import gzip

    user = Client(app)
    small = tmp_path / "observation.fits.gz"
    small.write_bytes(gzip.compress(SAMPLES[2].read_bytes()))
    large = tmp_path / "large.fits.gz"
    large.write_bytes(gzip.compress(b" " * (archive_staging.FILE_BYTES + 1)))
    key = user.add(small)
    user.add(large)
    ready, invalid = user.review()
    assert ready["status"] == "Ready" and invalid["status"] == "Invalid"
    assert user.confirm(key).status_code == 200
    assert (tree[2] / small.name).read_bytes() == small.read_bytes()


def test_cancel_review_and_reject_cancellation_during_publication(app):
    user = Client(app)
    user.add(SAMPLES[2])
    service = app.extensions["imports"]
    owner, batch = next(iter(service.batches.items()))
    with service.exclusive(owner, batch.path.name, "publish"):
        batch.touched -= archive_staging.RETENTION + 1
        service.timer.cancel()
        service.expire()
        assert not batch.cancelled
        assert user.remove().status_code == 409
    with service.exclusive(owner, batch.path.name, "review"):
        assert user.remove().status_code == 204
    assert not batch.path.exists()


def test_staged_digest_change_is_never_linked(app, tree, monkeypatch):
    monkeypatch.setattr(archive_import, "LINK_GROUP", 1)
    user = Client(app)
    first, last = (user.add(p) for p in SAMPLES[2:4])
    user.review()
    batch = next(iter(app.extensions["imports"].batches.values()))
    (batch.path / last / SAMPLES[3].name).write_bytes(SAMPLES[2].read_bytes())
    # Corruption in a later group must be found before linking the first one.
    assert user.confirm(first, last).status_code == 409
    assert not any((tree[2] / p.name).exists() for p in SAMPLES[2:4])


def test_upload_file_limit_configuration(tree, monkeypatch, tmp_path):
    setting = "RT4_ARCHIVE_MAX_UPLOAD_FILES"
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(setting, raising=False)
    assert pilot.configuration()[setting] == "3000"
    (tmp_path / "archive.conf").write_text(f"{setting}=4000\n")
    assert pilot.configuration()[setting] == "4000"
    monkeypatch.setenv(setting, "1")
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_MAX_UPLOAD_FILES=pilot.configuration()[setting])
    try:
        user = Client(app)
        assert 'data-limit="1"' in user.page.text
        first = user.add(SAMPLES[2])
        assert user.send(SAMPLES[3]).status_code == 413
        assert user.remove("/files/" + first).status_code == 204
        assert user.add(SAMPLES[3])
    finally:
        app.extensions["imports"].close()
    for bad in ("", "0", "-1", "3.5", "10001", "three"):
        monkeypatch.setenv(setting, bad)
        with pytest.raises(ValueError, match=setting):
            pilot.configuration()
    with pytest.raises(ArchiveConfigError, match=setting):
        create_app(config={"ARCHIVE_MAX_UPLOAD_FILES": True})


def test_large_confirmation_is_bounded_and_checks_review_ids(app):
    user = Client(app)
    assert 'data-limit="3000"' in user.page.text
    user.add(SAMPLES[2])
    user.review()
    # Full-sized selections still reach ownership and review validation.
    assert user.confirm(*(f"{i:032x}" for i in range(3000))).status_code == 422
    assert user.confirm("x" * 122000).status_code == 413


def test_duplicate_preview_and_private_metadata(app):
    user, other = Client(app), Client(app)
    key = user.add(SAMPLES[2])
    copy = user.add(SAMPLES[2], "alias.fits")
    user.add(SAMPLES[0], "archived.fits")
    url = user.url + "/duplicates"
    assert user.client.get(url, headers=user.headers).json["duplicates"] == 3
    assert user.remove("/files/" + copy).status_code == 204
    assert user.client.get(url, headers=user.headers).json["duplicates"] == 1
    row = user.review()[0]
    assert set(row["header"]) == {"OBJECT", "MOLECULE", "DATE-OBS"} and "primary" not in row
    detail = user.url + "/files/" + key
    assert "RESTFRQ" in user.client.get(detail, headers=user.headers).json["header"]
    for path in (detail, url):
        assert other.client.get(path, headers=other.headers).status_code == 404
        assert user.client.get(path).status_code == 403
    assert user.remove("/files/" + key).status_code == 204
    assert user.client.get(detail, headers=user.headers).status_code == 404
