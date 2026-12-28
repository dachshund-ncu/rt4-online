"""Private AVR conversion with a synthetic four-block observation."""

from importlib.metadata import version
from io import BytesIO
import json
from zipfile import ZipFile

from astropy.io import fits
import pytest

from rt4_online import create_app
from rt4_online.main import tools


def observation(source="Demo", date="290224"):
    header = ["???", " 12 0 1 43 30 12", "0 0 0 0", "125 30 45 15", "    " + date,
              "0 0 1", "99.5", "0", "0", "$$$",
              "     2048          2.000         0.5000000      -3.0000      6668.51807",
              source, "***", "23 59 59 31"]
    rows = (header + ["ignored"] * 256) * 2
    for factor in (1, -2):
        rows.extend(header)
        for i in range(256):
            rows.append(" " + "".join(f"{factor * (i * 8 + j):10.1f}" for j in range(8)))
    return ("\n".join(rows) + "\n").encode()


def setup(**kwargs):
    app = create_app(config={"TESTING": True, **kwargs})
    client = app.test_client()
    page = client.get("/tools")
    assert page.cache_control.no_store and "AVR → FITS" in page.text
    with client.session_transaction() as session:
        return client, session["csrf"]


def post(client, token, *parts, inspect=False, progress=False):
    return client.post("/tools/avr/" + ("inspect" if inspect else "convert"),
                       headers={"X-CSRF-Token": token, "Accept": tools.PROGRESS if progress else "*/*"},
                       data={"files": [(BytesIO(data), name) for name, data in parts]})


def test_preview_single_and_session():
    client, token = setup()
    other = client.application.test_client()
    other.get("/tools")
    source = ("noextension", observation())
    assert post(other, token, source).status_code == 403
    assert post(client, "wrong", source).status_code == 403
    item, = post(client, token, source, inspect=True).json["files"]
    assert item["metadata"]["source"] == "Demo" and item["metadata"]["rest_hz"] == 6668518070
    assert item["warnings"] and item["status"] == "ready"
    response = post(client, token, source)
    assert response.mimetype == "application/fits" and "noextension.fits" in response.headers["Content-Disposition"]
    with fits.open(BytesIO(response.data)) as hdus:
        assert hdus[1].header["SALSA"] == version("ncu-salsa-rt4")
        assert hdus[1].data["Pol 1"][1023] == 1.024
        assert hdus[1].data["Pol 2"][1023] == -2.048
    assert not client.application.extensions["resources"].active
    rejected = post(client, token, ("bad", b"unrelated"))
    assert rejected.status_code == 422 and "1080" in rejected.json["error"]
    assert post(client, token, ("bad", b"x" * 131073)).status_code == 422


@pytest.mark.parametrize("progress", [True, False])
def test_mixed_and_duplicate(progress):
    client, token = setup()
    with post(client, token, ("../a.dat", observation()), ("bad", b"x"), ("a.dat", observation("Two")),
              ("a-2", observation()), progress=progress) as response:
        stream = BytesIO(response.data)
        if progress:
            rows = [json.loads(stream.readline()) for _ in range(4)]
            summary = json.loads(stream.readline())
            assert summary["bytes"] == len(response.data) - stream.tell()
        with ZipFile(BytesIO(stream.read())) as archive:
            assert archive.namelist() == ["a.fits", "a-2.fits", "a-2-2.fits", "report.json"]
            report = json.loads(archive.read("report.json"))
            assert report["total"] == 4 and report["successful"] == 3 and report["failed"] == 1
            assert report["warnings"] == 3
            if progress:
                assert report["files"] == rows
            assert report["files"][2]["metadata"]["source"] == "Two"
            assert "1080" in report["files"][1]["error"]
            assert fits.getheader(BytesIO(archive.read("a.fits")), ext=1)["ORIGFILE"] == "a.dat"
    assert not client.application.extensions["resources"].active


@pytest.mark.parametrize("config,status", [
    ({"FITS_MAX_FILES": 1}, 413), ({"FITS_MAX_BYTES": 80000}, 413),
    ({"MAX_CONTENT_LENGTH": 1024}, 413), ({"RESOURCE_TEMP_BUDGET": 1024}, 503),
    ({"RESOURCE_MEMORY_BUDGET": 1024}, 503), ({"UPLOAD_CONCURRENCY": 0}, 503),
])
def test_limits(config, status):
    client, token = setup(**config)
    item = ("a", observation())
    assert post(client, token, item, item).status_code == status
    assert not client.application.extensions["resources"].active


def test_cancel_releases_spool_and_capacity(monkeypatch):
    client, token = setup(AVR_CONCURRENCY=1)
    item = ("a", observation())
    calls = []
    original = tools.process

    def track(file, *args):
        calls.append(file.stream.spool.file)
        return original(file, *args)

    monkeypatch.setattr(tools, "process", track)
    with post(client, token, item, item, progress=True) as response:
        assert response.status_code == 200 and len(calls) == 1 and not calls[0].closed
        assert post(client, token, item).status_code == 503
    assert len(calls) == 1 and calls[0].closed
    assert not client.application.extensions["resources"].active
    assert post(client, token, item).status_code == 200


def test_preserve_disagreeing_object_and_prefix():
    client, token = setup()
    item, = post(client, token, ("Star_12345678_AVR.DAT", observation()), inspect=True).json["files"]
    assert item["metadata"]["source"] == "Demo" and item["output"] == "Star_12345678_AVR.fits"
    assert any("OBJECT" in warning for warning in item["warnings"])
