"""Downloads use only authorized catalogue rows and untouched FITS bytes."""

from hashlib import sha256
from io import BytesIO
import os
from zipfile import ZipFile

import pytest

from rt4_online import archive_download, create_app
from rt4_online.archive_live import refresh
from test_archive import entries, open_request, pilot  # noqa: F401
from benchmark_archive_download import check_desktop
from test_archive_flags import snapshot
from test_archive_collections import OTHER, variant
from test_archive_live import KEY, config, tree  # noqa: F401
from test_transitions import X_KEY, X_CARDS
from test_viewer import dataset_url

URL = "/archive/download"


def choose(client, ids):
    assert client.get("/archive").status_code == 200
    with client.session_transaction() as session:
        data = dict(csrf=session["csrf"], dataset_id=ids)
    response = client.post(URL + "/list", data=data)
    assert response.status_code == 200
    rows = response.json["observations"]
    assert all("/" not in row["filename"] for row in rows)
    return dict(data, selection=response.json["selection"], observation=[str(r["id"]) for r in rows])


def check_zip(response, paths, names=None, flags=()):
    assert response.status_code == 200 and response.mimetype == "application/zip"
    prefix = "/".join(paths[0].parts[-3:-1]) + "/"
    files = [prefix + n for n in (names or [p.name for p in paths])]
    with ZipFile(BytesIO(response.data)) as archive:
        sidecar = prefix + "flagged_obs.dat"
        assert archive.namelist() == files + ([sidecar] if flags else [])
        if flags:
            assert archive.read(sidecar) == "".join(n + "\n" for n in flags).encode()
        if desktop := os.getenv("RT4_DESKTOP_PROBE"):
            check_desktop(archive, desktop, files, set(flags))
        for name, path in zip(files, paths, strict=True):
            assert archive.getinfo(name).compress_type == 0
            assert sha256(archive.read(name)).digest() == sha256(path.read_bytes()).digest()


def test_pinned_download_and_permissions(pilot):  # noqa: F811
    app = create_app(config=pilot)
    client = app.test_client()
    a, b, hidden = (entry["dataset_id"] for entry in entries(pilot))
    data = choose(client, [a])
    assert client.post(URL, data=dict(data, path="../outside")).status_code == 400
    assert client.post(URL, data=dict(data, csrf="")).status_code == 403
    assert app.test_client().post(URL, data=data).status_code == 403
    for group in ([a, b], [a, a], [hidden], ["../../secret"], []):
        assert client.post(URL, data=dict(data, dataset_id=group)).status_code == 404
    for invalid in ([], ["0", "0"], ["2"], ["-1"], ["../extra.fits"], ["flagged_obs.dat"]):
        assert client.post(URL, data=dict(data, observation=invalid)).status_code == 400
    paths = [pilot["ARCHIVE_ROOT"] / r["path"] for r in entries(pilot)[0]["observations"]]
    with client.post(URL, data=data) as response:
        check_zip(response, paths)
    assert not app.extensions["workspaces"].current("missing", None)
    assert open_request(client, b).status_code == 200
    workspace = dataset_url(client)
    with client.post(URL, data=dict(data, observation=["1"])) as response:
        assert response.data == paths[1].read_bytes()
        assert response.mimetype == "application/fits" and response.headers["Content-Disposition"].endswith(paths[1].name)
    assert dataset_url(client) == workspace


def test_native_aliases_and_collision(tree):  # noqa: F811
    root, index, band = tree
    other = variant(band / "run/b.fits", "CepA", 1, short=True)
    refresh(root, index)
    client = create_app(config=config(root, index, (KEY, OTHER))).test_client()
    data = choose(client, [KEY, OTHER])
    assert len(data["observation"]) == 3
    with client.post(URL, data=dict(data, observation=["2", "1"])) as response:
        check_zip(response, [band / "b.fits", other], ["b.fits", "b__2.fits"])
    with client.post(URL, data=data) as response:
        check_zip(response, [band / "a.fits", band / "b.fits", other], ["a.fits", "b.fits", "b__2.fits"], ["a.fits"])
    assert client.post(URL, data=dict(data, dataset_id=[OTHER], observation=["0"])).status_code == 409
    with client.post(URL, data=choose(client, [OTHER])) as response:
        assert response.data == other.read_bytes()


def test_two_rest_settings(tree):  # noqa: F811
    root, index, band = tree
    x = band.parent / "x_band"
    paths = [variant(x / f"{i}.fits", "cepa", i, short=bool(i),
                     **dict(X_CARDS, FREQ=f, RESTFRQ=f)) for i, f in enumerate((12178594730, 12178595000))]
    refresh(root, index)
    client = create_app(config=config(root, index, (X_KEY,))).test_client()
    with client.post(URL, data=choose(client, [X_KEY])) as response:
        check_zip(response, paths)


def test_limits_and_interrupted_delivery(tree):  # noqa: F811
    root, index, _ = tree
    app = create_app(config=dict(config(root, index), ARCHIVE_DOWNLOAD_CONCURRENCY=1))
    client = app.test_client()
    data = choose(client, [KEY])
    oversized = client.post(URL, data=dict(data, observation="1" * 524289))
    assert oversized.status_code == 413 and oversized.mimetype == "text/plain"
    for key in ("ARCHIVE_DOWNLOAD_MAX_FILES", "ARCHIVE_DOWNLOAD_MAX_BYTES"):
        previous = app.config[key]
        app.config[key] = 1
        assert client.post(URL, data=data).status_code == 413
        app.config[key] = previous
    response = client.post(URL, data=data, buffered=False)
    assert response.status_code == 200
    assert client.post(URL, data=data).status_code == 503
    response.close()
    assert not app.extensions["resources"].active


@pytest.mark.parametrize("change", ["missing", "same_size", "symlink", "refresh", "during", "disk"])
def test_failed_generation(tree, monkeypatch, change):  # noqa: F811
    root, index, band = tree
    app = create_app(config=config(root, index))
    client = app.test_client()
    data = choose(client, [KEY])
    path = band / "b.fits"
    if change == "same_size":
        path.write_bytes(b"x" * path.stat().st_size)
    elif change in ("missing", "symlink"):
        path.unlink()
        if change == "symlink":
            path.symlink_to(band / "a.fits")
    else:
        def publish():
            variant(band / "new.fits", "cepa")
            refresh(root, index)
        if change == "refresh":
            publish()
        else:
            original = archive_download.prepare

            def race(*args):
                result = original(*args)
                if change == "disk":
                    raise OSError("private path")
                publish()
                return result

            monkeypatch.setattr(archive_download, "prepare", race)
    response = client.post(URL, data=data)
    assert response.status_code == 409 and "Content-Disposition" not in response.headers
    assert str(root) not in response.text and "private path" not in response.text
    assert not app.extensions["resources"].active


def test_filtered_flags_and_all_flagged(tmp_path):
    settings, key, sidecar = snapshot(tmp_path, b"path/a.fits\r\nb.fits\na.fits\nabsent.fits\n")
    client = create_app(config=settings).test_client()
    data = choose(client, [key])
    a, b, c = [sidecar.parent / f"{n}.fits" for n in "abc"]
    for rows, paths, flags in ((["0", "1", "2"], [a, b, c], ["a.fits", "b.fits"]),
                               (["1", "0"], [a, b], ["a.fits", "b.fits"]),
                               (["1", "2"], [b, c], ["b.fits"])):
        with client.post(URL, data=dict(data, observation=rows)) as response:
            check_zip(response, paths, flags=flags)
    sidecar.unlink()
    assert client.post(URL, data=data).status_code == 409
    with client.post(URL, data=dict(data, observation=["0"])) as response:
        assert response.data == a.read_bytes()


def test_collision_flags_and_reserved_names(tree):  # noqa: F811
    root, index, band = tree
    other = variant(band / "run/b.fits", "CepA", 1, short=True)
    third = variant(band / "b__2.fits", "CepA", 2)
    (band / "flagged_obs.dat").write_text("b.fits\n")
    refresh(root, index)
    client = create_app(config=config(root, index, (KEY, OTHER))).test_client()
    data = choose(client, [KEY, OTHER])
    with client.post(URL, data=data) as response:
        check_zip(response, [band / "a.fits", band / "b.fits", other, third],
                  ["a.fits", "b.fits", "b__3.fits", "b__2.fits"], ["b.fits", "b__3.fits"])


@pytest.mark.parametrize("change", ["new", "removed", "same_size", "published", "symlink"])
def test_flag_only_change(tree, monkeypatch, change):  # noqa: F811
    root, index, band = tree
    sidecar = band / "flagged_obs.dat"
    if change == "new":
        sidecar.unlink()
        refresh(root, index)
    app = create_app(config=config(root, index))
    client = app.test_client()
    data = choose(client, [KEY])
    original = archive_download.prepare

    def race(*args):
        result = original(*args)
        if change in ("removed", "symlink"):
            sidecar.unlink()
            if change == "symlink":
                sidecar.symlink_to(band / "a.fits")
        else:
            sidecar.write_text("b.fits\n")
        return result

    if change == "published":
        sidecar.write_text("b.fits\n")
        refresh(root, index)
        fresh = choose(client, [KEY])
        with client.post(URL, data=fresh) as response:
            check_zip(response, [band / "a.fits", band / "b.fits"], flags=["b.fits"])
    else:
        monkeypatch.setattr(archive_download, "prepare", race)
    response = client.post(URL, data=data)
    assert response.status_code == 409 and "Refresh" in response.text
    assert "Content-Disposition" not in response.headers and not app.extensions["resources"].active


def test_zip_budget_includes_flags_and_paths(tree):  # noqa: F811
    root, index, _ = tree
    app = create_app(config=config(root, index))
    client = app.test_client()
    data = choose(client, [KEY])
    with client.post(URL, data=data) as response:
        app.config["ARCHIVE_DOWNLOAD_MAX_BYTES"] = len(response.data) - 1
    assert client.post(URL, data=data).status_code == 413
    assert not app.extensions["resources"].active


def test_case_sensitive_flag_after_portable_rename(tree):  # noqa: F811
    root, index, band = tree
    other = variant(band / "B.fits", "CepA", 2)
    (band / "flagged_obs.dat").write_text("B.fits\n")
    refresh(root, index)
    client = create_app(config=config(root, index, (KEY, OTHER))).test_client()
    with client.post(URL, data=choose(client, [KEY, OTHER])) as response:
        check_zip(response, [band / "a.fits", band / "b.fits", other],
                  ["a.fits", "b.fits", "B__2.fits"], ["B__2.fits"])
