"""All filesystem effects are confined to pytest's private disposable archives."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import logging
from shutil import copyfile
from threading import Event

from astropy.io import fits
import pytest

from rt4_online import (archive_import, archive_live, archive_staging, create_app, pilot)
from rt4_online.archive import ArchiveConfigError
from rt4_online.archive_live import refresh
from rt4_online.operations import events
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
    def __init__(self, app, client=None):
        self.client = client if client is not None else app.test_client()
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
        "Ready", "Duplicate", "Filename conflict", "New source", "Possible re-reduction", "Invalid",
        "Possible re-reduction", "Invalid"]
    assert "Historical MOLECULE" in str(list(rows.values())[6]["warnings"])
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
    assert user.confirm("x" * 437000).status_code == 413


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


def groups(user, names=None):
    if names is None:
        result = user.client.get(user.url, headers=user.headers)
    else:
        result = user.client.post(user.url + "/names", headers=user.headers, json=names)
    assert result.status_code == 200, result.text
    user.revision = result.json["revision"]
    return result.json["rows"], result.json["groups"]


def test_new_source_group_edit_confirm_refresh_and_duplicates(tree, app, tmp_path):
    root, index, band = tree
    user = Client(app)
    cards = dict(OBJECT="new", SRC_RA="22h21m22s", SRC_DEC="63d51m13s", RADESYS="FK5")
    files = [amended(tmp_path, f"obs{i}.fits", **cards, **{"DATE-OBS": t, "TIME": t})
             for i, t in enumerate(("2020-05-01T10:00:00", "2020-05-02T10:00:00"))]
    ids = [user.add(p) for p in files]
    rows, proposals = groups(user)
    key, = proposals
    assert {r["status"] for r in rows} == {"New source"}
    assert proposals[key]["count"] == 2 and proposals[key]["name"] == "107.287+5.639"
    assert "109.871+2.114" in str(proposals[key]["warnings"])
    old = user.revision
    names = {key: "107.29+5.64"}
    assert user.confirm(*ids, sources=names).status_code == 422
    rows, proposals = groups(user, names)
    assert user.confirm(*ids, sources=names, revision=old).status_code == 409
    assert user.confirm(*ids).status_code == 422
    target = root / names[key] / "m_band"
    assert not target.parent.exists()
    assert user.confirm(*ids, sources=names).status_code == 200
    assert all((target / p.name).read_bytes() == p.read_bytes() for p in files)
    assert document(index)["stats"]["scanned"] == 2
    assert not refresh(root, index)["published"]
    assert open_request(user.client, key).status_code == 200
    other = Client(app)
    for p in files:
        other.add(p)
    rows, proposals = groups(other)
    assert not proposals and [r["status"] for r in rows] == ["Duplicate", "Duplicate"]


def test_missing_frame_names_aliases_and_collisions(tree, app, tmp_path):
    root, index, band = tree
    user = Client(app)
    first = user.add(amended(tmp_path, OBJECT="other"))
    rows, proposals = groups(user)
    key, = proposals
    assert not proposals[key]["name"] and proposals[key]["blocked"]
    for name in ("", "1", "..", "/absolute", "107.29+5.64/m_band", "107.29+5.64\n", "360.00+1.00",
                 "107.00-90.10", None, 12):
        response = user.client.post(user.url + "/names", headers=user.headers, json={key: name})
        assert response.status_code == 422
    for name in (band.parent.name, "109.871+2.114"):
        assert groups(user, {key: name})[1][key]["blocked"]
        assert user.confirm(first, sources={key: name}).status_code == 422
    second = user.add(amended(tmp_path, "same.fits", OBJECT="distinct"))
    _, proposals = groups(user)
    assert len(proposals) == 2
    names = {k: "107.29+5.64" for k in proposals}
    assert all(g["blocked"] for g in groups(user, names)[1].values())
    assert user.confirm(first, second, sources=names).status_code == 422
    assert user.remove().status_code == 204
    user = Client(app)
    user.add(amended(tmp_path, "case.fits", OBJECT="CEPA"))
    _, proposals = groups(user)
    key, = proposals
    assert "alias" in groups(user, {key: "107.29+5.64"})[1][key]["blocked"]
    assert not (root / "107.29+5.64").exists()


def test_create_missing_verified_band_only(tree, app, tmp_path):
    root, index, band = tree
    user = Client(app)
    path = amended(tmp_path, "x.fits", MOLECULE="CH3OH 12178", FREQ=12178595000., RESTFRQ=12178595000.)
    item = user.add(path)
    rows, proposals = groups(user)
    key, = proposals
    group = proposals[key]
    assert group["existing"] and group["name"] == band.parent.name and group["band"] == "x_band"
    assert rows[0]["status"] == "New band"
    assert user.confirm(item).status_code == 422
    assert user.confirm(item, sources={key: band.parent.name}).status_code == 200
    assert (band.parent / "x_band/x.fits").read_bytes() == path.read_bytes()
    assert not refresh(root, index)["published"]
    assert {KEY, key} == document(index)["datasets"].keys()


def test_creation_race_symlink_and_failure_cleanup(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    user = Client(app)
    item = user.add(amended(tmp_path, OBJECT="new"))
    _, proposals = groups(user)
    key, = proposals
    names = {key: "107.29+5.64"}
    groups(user, names)
    target = root / names[key]
    target.symlink_to(tmp_path)
    assert user.confirm(item, sources=names).status_code == 409
    assert target.is_symlink() and not (tmp_path / "m_band").exists()
    target.unlink()
    groups(user, names)

    def fail(*args):
        raise OSError("No space")

    monkeypatch.setattr(archive_import, "prepare", fail)
    assert user.confirm(item, sources=names).status_code == 503
    assert not target.exists()
    assert not refresh(root, index)["published"]
    assert not archive_import.pending_path(index).exists()


def test_new_source_equal_time_still_requires_review(app, tmp_path):
    user = Client(app)
    user.add(amended(tmp_path, "one.fits", OBJECT="other"))
    user.add(amended(tmp_path, "two.fits", OBJECT="other", CALIB=44))
    assert [r["status"] for r in user.review()] == ["Possible re-reduction"] * 2


def test_new_source_positions_and_frame_conflicts(app, tmp_path):
    user = Client(app)
    user.add(amended(tmp_path, "bad.fits", OBJECT="bad", RADESYS="ICRS", RADECSYS="FK5"))
    user.add(amended(tmp_path, "near.fits", OBJECT="other", RADESYS="ICRS"))
    user.add(amended(tmp_path, "far.fits", OBJECT="other", RADESYS="ICRS", SRC_RA="12h01m01s",
                     **{"DATE-OBS": "2021-01-01", "TIME": "2021-01-01"}))
    rows, proposals = groups(user)
    assert rows[0]["status"] == "Invalid"
    group, = proposals.values()
    assert not group["name"] and "Different Galactic" in str(group["warnings"])


def test_historical_pair_needs_both_original_paths_and_digests(app, tree, tmp_path):
    root, index, band = tree
    other = root / "107.29+5.64" / "m_band"
    other.mkdir(parents=True)
    paths = [amended(tmp_path, f"obs{i}.fits", OBJECT="other", CALIB=i) for i in range(2)]
    for p in paths:
        copyfile(p, other / p.name)
    (other / "flagged_obs.dat").write_text(paths[1].name + "\n")
    refresh(root, index)
    copyfile(index, index.with_name(index.name + ".history"))
    other.parent.rename(tmp_path / "holdout")
    refresh(root, index)
    user = Client(app)
    a = user.add(paths[0])
    different = user.add(amended(tmp_path, "changed.fits", OBJECT="other", CALIB=45), paths[1].name)
    conflict = user.review()
    assert [r["status"] for r in conflict] == ["Possible re-reduction"] * 2
    assert "Prior SHA-256" in str(conflict[1]["reasons"])
    user.remove("/files/" + different)
    b = user.add(paths[1])
    rows, proposals = groups(user)
    key, = proposals
    assert proposals[key]["restored"] == [p.name for p in paths]
    assert "Historical flags" in str(proposals[key]["warnings"])
    assert user.confirm(a, b).status_code == 422
    assert user.confirm(a, b, sources={key: "107.29+5.64"}).status_code == 200
    assert not (other / "flagged_obs.dat").exists()
    assert all((other / p.name).read_bytes() == p.read_bytes() for p in paths)


def test_partial_new_source_recovery(app, tree, tmp_path, monkeypatch):
    root, index, band = tree
    user = Client(app)
    files = [amended(tmp_path, f"obs{i}.fits", OBJECT="other", **{"DATE-OBS": t, "TIME": t})
             for i, t in enumerate(("2020-05-01T10:00:00", "2020-05-02T10:00:00"))]
    ids = [user.add(p) for p in files]
    _, proposals = groups(user)
    key, = proposals
    names = {key: "107.29+5.64"}
    groups(user, names)
    original = archive_import.link

    def interrupt(*args):
        original(*args)
        raise SystemExit

    monkeypatch.setattr(archive_import, "link", interrupt)
    with pytest.raises(SystemExit):
        user.confirm(*ids, sources=names)
    assert archive_import.pending_path(index).exists()
    refresh(root, index)
    assert not archive_import.pending_path(index).exists()
    assert document(index)["datasets"][key]["observation_count"] == 1
    target = root / names[key] / "m_band"
    assert (target / files[0].name).read_bytes() == files[0].read_bytes()
    assert not (target / files[1].name).exists()


def test_explicit_dataset_allowlist_cannot_create_new_source(tree, tmp_path):
    app = pilot_app(tree, ARCHIVE_ENABLE_ALL=False, ARCHIVE_ENABLED=[KEY], ARCHIVE_ALLOW_UPLOADS=True)
    try:
        user = Client(app)
        item = user.add(amended(tmp_path, OBJECT="other", RADESYS="ICRS"))
        assert user.review()[0]["status"] == "Requires review"
        assert user.confirm(item).status_code == 422
    finally:
        app.extensions["imports"].close()


def stage_band(user, tmp_path, raw=b"x.fits\n"):
    fits = amended(tmp_path, "x.fits", MOLECULE="CH3OH 12178", FREQ=12178595000., RESTFRQ=12178595000.)
    item = user.add(fits)
    path = tmp_path / "flagged_obs.dat"
    path.write_bytes(raw)
    flag = user.add(path)
    _, proposals = groups(user)
    key, = proposals
    return item, flag, key, dict(sources={key: proposals[key]["name"]}, flags={flag: key})


def flag_review(user):
    result = user.client.get(user.url, headers=user.headers)
    assert result.status_code == 200, result.text
    user.revision = result.json["revision"]
    return result.json["flags"]


def test_import_original_flags_and_restore(app, tree, tmp_path):
    root, index, band = tree
    app.extensions["imports"].max_files = 2
    user = Client(app)
    raw = b"old/x.fits\r\nx.fits\n\nX.fits\r\nhistorical.fits"
    item, flag, key, request = stage_band(user, tmp_path, raw)
    time = "2020-05-01T10:00:00"
    second = user.add(amended(tmp_path, "y.fits", MOLECULE="CH3OH 12178", FREQ=12178595000.,
                              RESTFRQ=12178595000., **{"DATE-OBS": time, "TIME": time}))
    assert user.send(SAMPLES[2]).status_code == 413
    summary, = flag_review(user)
    assert summary["id"] == flag and summary["proposed"] == key
    assert summary["records"] == 4 and summary["matches"] == {item: 2}
    assert summary["sha256"] == sha256(raw).hexdigest()
    result = user.confirm(item, second, **request)
    assert result.status_code == 200 and result.json["flag_lists"] == 1
    assert result.json["committed"] == [item, second]
    target = band.parent / "x_band"
    assert (target / "flagged_obs.dat").read_bytes() == raw
    assert (target / "x.fits").read_bytes() == (tmp_path / "x.fits").read_bytes()
    assert document(index, "datasets/" + key)["flag_file"]["sha256"] == summary["sha256"]
    assert not refresh(root, index)["published"]
    session = Session(app, key)
    assert session.flags()["unmatched"] == 2
    assert [o["filename"] for o in session.flags()["observations"] if o["archived"]] == ["x.fits"]
    assert len(session.dataset.observation_ids) == 1
    session.edit()
    assert len(session.client.get(session.url).json["observations"]) == 2
    assert len(Session(app, key).dataset.observation_ids) == 1
    assert (target / "flagged_obs.dat").read_bytes() == raw


def test_import_all_excluded_still_archived(app, tree, tmp_path):
    root, index, band = tree
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path)
    assert user.confirm(item, **request).status_code == 200
    assert (band.parent / "x_band/x.fits").exists()
    assert document(index)["datasets"][key]["observation_count"] == 1
    result = open_request(user.client, key)
    assert result.status_code == 422 and "No FITS observations remain" in result.text


@pytest.mark.parametrize("raw", [b"\xff", b"one\x00two"])
def test_malformed_list_cannot_be_ignored(app, tree, tmp_path, raw):
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path, raw)
    summary, = flag_review(user)
    assert summary["reasons"] and summary["proposed"] is None
    assert user.confirm(item, **request).status_code == 422
    assert user.remove("/files/" + flag).status_code == 204
    assert user.confirm(item, sources=request["sources"]).status_code == 409
    assert not flag_review(user)
    assert user.confirm(item, sources=request["sources"]).status_code == 200
    assert not (tree[2].parent / "x_band/flagged_obs.dat").exists()


def test_explicit_flag_assignment_for_multiple_sources_and_lists(app, tree, tmp_path):
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path)
    other = user.add(amended(tmp_path, "other.fits", OBJECT="new", SRC_RA="22h21m22s",
                             SRC_DEC="63d51m13s", RADESYS="FK5"))
    summary, = flag_review(user)
    assert summary["proposed"] is None
    path = tmp_path / "flagged_obs.dat"
    path.write_bytes(b"future.fits\n")
    second = user.add(path)
    _, proposals = groups(user)
    new, = proposals.keys() - {key}
    sources = {k: v["name"] for k, v in proposals.items()}
    assert all(f["proposed"] is None for f in flag_review(user))
    for assignments in ({}, {flag: key}, {flag: key, second: key}, {flag: KEY, second: new},
                        {"unknown": key, second: new}, [key, new]):
        assert user.confirm(item, other, sources=sources, flags=assignments).status_code == 422
    assert user.confirm(item, other, sources=sources, flags={flag: key, second: new}).status_code == 200
    assert (tree[0] / sources[new] / "m_band/flagged_obs.dat").read_bytes() == path.read_bytes()
    assert (tree[2].parent / "x_band/flagged_obs.dat").read_bytes() == b"x.fits\n"
    assert Session(app, new).flags()["unmatched"] == 1


def test_existing_list_conflict_and_limits(app, tree, tmp_path, monkeypatch):
    user = Client(app)
    item = user.add(SAMPLES[2])
    path = tmp_path / "flagged_obs.dat"
    path.write_bytes(b"x" * (1024 * 1024 + 1))
    assert user.send(path).status_code == 413
    path.write_bytes(b"b.fits\n")
    monkeypatch.setattr(archive_staging, "MAX_LISTS", 1)
    flag = user.add(path)
    assert user.send(path).status_code == 413
    summary, = flag_review(user)
    assert "conflict" in str(summary["reasons"])
    assert user.confirm(item, flags={flag: KEY}).status_code == 422
    assert user.confirm(item).status_code == 422
    other = Client(app)
    assert other.client.delete(user.url + "/files/" + flag, headers=other.headers).status_code == 404
    assert user.remove("/files/" + flag).status_code == 204
    user.review()
    assert user.confirm(item).status_code == 200
    assert (tree[2] / "flagged_obs.dat").read_bytes() == b"a.fits\n"


@pytest.mark.parametrize("after_fits", [False, True])
def test_flag_recovery_with_and_without_observations(tree, app, tmp_path, monkeypatch, after_fits):
    root, index, band = tree
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path, b"x.fits\nhistorical.fits\n")
    original = archive_import.link

    def interrupt(root, fd, record, committed):
        original(root, fd, record, committed)
        if record["id"] == (item if after_fits else flag):
            raise SystemExit

    monkeypatch.setattr(archive_import, "link", interrupt)
    with pytest.raises(SystemExit):
        user.confirm(item, **request)
    target = band.parent / "x_band"
    assert (target / "flagged_obs.dat").exists() and archive_import.pending_path(index).exists()
    refresh(root, index)
    assert not archive_import.pending_path(index).exists()
    assert target.exists() == after_fits
    if after_fits:
        assert (target / "flagged_obs.dat").read_bytes() == b"x.fits\nhistorical.fits\n"
        assert document(index, "datasets/" + key)["flag_file"]["path"].endswith("x_band/flagged_obs.dat")
        assert open_request(user.client, key).status_code == 422


def test_late_list_conflict_never_overwrites_or_unlinks_external_file(tree, app, tmp_path, monkeypatch):
    root, index, band = tree
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path)
    original = archive_import.link
    target = band.parent / "x_band/flagged_obs.dat"

    def collide(*args):
        target.write_bytes(b"external\n")
        original(*args)

    monkeypatch.setattr(archive_import, "link", collide)
    result = user.confirm(item, **request)
    assert result.status_code == 503 and "Flag list conflict" in result.json["error"]
    refresh(root, index)
    assert target.read_bytes() == b"external\n"
    assert not (target.parent / "x.fits").exists()


def test_changed_staged_list_rejected_before_creation(app, tree, tmp_path):
    user = Client(app)
    item, flag, key, request = stage_band(user, tmp_path)
    batch = next(iter(app.extensions["imports"].batches.values()))
    (batch.path / flag / "flagged_obs.dat").write_bytes(b"y.fits\n")
    assert user.confirm(item, **request).status_code == 409
    assert user.client.get(user.url, headers=user.headers).status_code == 409
    assert not (tree[2].parent / "x_band").exists()


def test_empty_list_with_declared_length_is_preserved(tree, tmp_path):
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_MAX_UPLOAD_FILES=1)
    try:
        user = Client(app)
        item = user.add(amended(tmp_path, "x.fits", MOLECULE="CH3OH 12178",
                                FREQ=12178595000., RESTFRQ=12178595000.))
        response = user.client.post(user.url + "/files", headers={**user.headers, "X-FITS-Name": "flagged_obs.dat"},
                                    content_type="application/octet-stream", environ_overrides={"CONTENT_LENGTH": "0"})
        assert response.status_code == 200 and response.json["valid"]
        summary, = flag_review(user)
        assert not summary["records"] and not summary["matches"]
        key = summary["proposed"]
        result = user.confirm(item, sources={key: tree[2].parent.name}, flags={summary["id"]: key})
        assert result.status_code == 200
        assert (tree[2].parent / "x_band/flagged_obs.dat").read_bytes() == b""
        assert not Session(app, key).flags()["observations"][0]["archived"]
    finally:
        app.extensions["imports"].close()

def test_recheck_import_cache_before_second_scan(tree, app, monkeypatch):
    user = Client(app)
    item = user.add(SAMPLES[2], "new.fits")
    user.review()
    read = archive_live.ZipFile.read
    reads = []

    def mismatch(self, name, *args, **kwargs):
        raw = read(self, name, *args, **kwargs)
        if name == "cache.json":
            reads.append(name)
            if len(reads) == 2:
                return raw + b" "
        return raw

    with monkeypatch.context() as patch:
        patch.setattr(archive_live.ZipFile, "read", mismatch)
        result = user.confirm(item)
    assert len(reads) == 2
    root, index, band = tree
    assert (band / "new.fits").read_bytes() == SAMPLES[2].read_bytes()
    assert result.json["error"] and archive_import.pending_path(index).exists()
    refresh(root, index)
    assert not archive_import.pending_path(index).exists()
    assert document(index)["datasets"][KEY]["observation_count"] == 3
