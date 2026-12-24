"""Offline RAW-to-viewer exercise using private copies of g30p398_20160517.tar.bz2."""

import argparse
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from ncu_salsa_rt4 import FitsSpectrum
import numpy as np

from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
from science_response import decode
from test_archive import open_request
from test_archive_import import Client, groups
from test_archive_write import pilot_app
from test_handoff import credentials, viewer_url
from test_transitions import M, SETTINGS


def retune(raw, hz):
    """Change only the four REST tokens per scan. These are synthetic declarations."""
    result = BytesIO()
    with tarfile.open(raw, "r:bz2") as source, tarfile.open(fileobj=result, mode="w:bz2") as target:
        for member in source:
            assert member.isfile()
            data = source.extractfile(member).read()
            rest, = (line for line in data.splitlines() if line.startswith(b"REST "))
            assert rest.split() == [b"REST"] + [b"6668.518"] * 4
            token = f"{hz / 1e6:.6f}".rstrip("0").encode()
            data = data.replace(rest, rest.replace(b"6668.518", token), 1)
            member.size = len(data)
            target.addfile(member, BytesIO(data))
    result.seek(0)
    return result


def automate(client, headers, selection, name, **settings):
    url = "/ssddr/review/automation"
    response = client.post(url, headers=headers, json=dict(id=name, entries=selection, settings=settings))
    assert response.status_code == 202, response.text
    deadline = monotonic() + 120
    while monotonic() < deadline:
        batch = client.get(url, headers=headers, query_string=dict(id=name)).json["batch"]
        if batch["done"]:
            return batch
        sleep(.1)
    raise TimeoutError(name)


def reduce_product(client, headers, stream, label):
    base = "/ssddr/review"
    response = client.post(base, headers=headers, data=dict(
        archive=(stream, "g30p398_20160517.tar.bz2"), mode="frequency-switch", table_calibration="off"))
    assert response.status_code == 200, response.text
    entry = response.json["entry"]
    selection = [dict(id=entry["id"], revision=entry["revision"])]
    if label == "OH 1665":
        invalid = dict(id="invalid", entries=selection, bbcs=[2, 5])
        response = client.post(base + "/automation", headers=headers, json=invalid)
        assert response.status_code == 422 and "BBC slots" in response.text
        failed = automate(client, headers, selection, "missing-table", calibration="table")
        assert failed["failed"] == 1 and "No imported calibration table" in failed["updates"][0]["error"], failed
        assert not client.get(base + "/products", headers=headers).json["products"]
    batch = automate(client, headers, selection, "transfer")
    assert batch["completed"] == 1, batch
    product, = client.get(base + "/products", headers=headers).json["products"]
    current = product["entry"]
    assert current["id"] == entry["id"] and not current["calibrated"]
    token = product["token"]
    download = client.get(f'{base}/{current["id"]}/fits/{token}')
    assert download.status_code == 200
    return download.data, f'{current["id"]}:{current["revision"]}:{token}'


def exercise(app, root, index, raw, label, band, hz):
    client = app.test_client()
    csrf, headers = credentials(client)
    stream = raw.open("rb") if label == M else retune(raw, hz)
    data, selection = reduce_product(client, headers, stream, label)
    response = client.post("/ssddr/review/archive", headers=headers, data=dict(
        csrf=csrf, action="new", generation="", selection=selection))
    assert response.status_code == 200, response.text
    user = Client(app, client)
    assert user.url.endswith(response.json["batch"])
    rows, proposals = groups(user)
    row, = rows
    key = dataset_id("g30p398", label)
    assert row["header"]["MOLECULE"] == row["identified_transition"] == label, row
    assert row["rest_frequency_hz"] == hz
    assert proposals[key]["band"] == band
    names = {key: "30.398-0.296"}
    rows, _ = groups(user, names)
    row, = rows
    assert row["status"] == ("New source" if label == M else "New band")
    target = root / names[key] / band / row["path"]
    assert root / row["destination"] == target
    assert not target.exists()
    result = user.confirm(row["id"], sources=names)
    assert result.status_code == 200, result.text
    assert target.read_bytes() == data and not refresh(root, index)["published"]
    assert open_request(client, key).status_code == 200
    manifest = client.get(viewer_url(client)).json
    item, = manifest["observations"]
    assert item["filename"] == target.name
    direct = FitsSpectrum(str(target))
    for pol, field in SAMPLE_ARRAYS.items():
        with client.get(manifest["dynamic_url"], query_string=dict(layout="native", pol=pol)) as response:
            packet = decode(response)["data"]
        np.testing.assert_array_equal(packet["velocity"], direct.velocity_table)
        np.testing.assert_array_equal(packet["amplitude"], getattr(direct, field))
    print(label, row["status"], target.relative_to(root), len(data), "bytes", flush=True)


def check(raw):
    with TemporaryDirectory() as work:
        root, index = Path(work) / "live", Path(work) / "index.zip"
        root.mkdir()
        refresh(root, index)
        app = pilot_app((root, index, None), ARCHIVE_ALLOW_UPLOADS=True)
        try:
            for _, label, band, _, hz, _ in SETTINGS:
                exercise(app, root, index, raw, label, band, hz)
        finally:
            app.extensions["imports"].close()
            app.extensions["ssddr"].extensions["ssddr_storage"].cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    check(parser.parse_args().raw)
