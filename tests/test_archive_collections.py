"""Scientific, authorization and publication regressions for logical archive selections."""

from hashlib import sha256
import json

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
import numpy as np
import pytest

from rt4_online import archive, archive_write, create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
from science_response import decode, read_science
from test_archive import digest, entries, open_request, pilot
from test_archive_import import Client
from test_archive_live import KEY, config, document, tree
from test_archive_write import Session, operator, pilot_app
from test_rotation import operate
from test_transitions import M, X, X_CARDS, X_KEY, policy
from test_viewer import SAMPLES, dataset_url, upload


OTHER = dataset_id("CepA", M)
THIRD = dataset_id("CepA_HW2", M)


def variant(path, label, i=0, *, short=False, **cards):
    path.parent.mkdir(parents=True, exist_ok=True)
    with fits.open(SAMPLES[i]) as hdus:
        table = hdus[1]
        table.header.update(OBJECT=label, **cards)
        if short:
            table.data = table.data[:1024].copy()
        hdus.writeto(path)
    return path


@pytest.mark.parametrize("selection", [[KEY], [KEY, OTHER]])
def test_undo_all_loaded_collection_only(tree, selection):
    root, index, band = tree
    variant(band / "alias.fits", "CepA", 2)
    other_band = root / "111.111+2.222" / "m_band"
    variant(other_band / "other.fits", "CepA_HW2", 3)
    refresh(root, index)
    app = create_app(config=config(root, index, (KEY, OTHER, THIRD)))
    before = {path: path.read_bytes() for path in root.rglob("*.fits")}

    def edited(keys, folder=band.parent.name):
        client = app.test_client()
        client.get("/archive")
        assert open_request(client, keys).status_code == 200
        url = dataset_url(client)
        manifest = client.get(url).json
        assert manifest["archive_source"] == folder
        assert len(manifest["observations"]) == len(keys)  # flagged a.fits stays excluded
        result = operate(client, url, "rotate", 0, len(keys) - 1, channels=5, pol="both")
        assert result.json["rotation"]["count"] == len(keys)
        return client, result.json["dataset_url"]

    active, url = edited(selection)
    others = [edited(selection), edited([THIRD], other_band.parent.name)]
    manifest = active.get(url).json
    assert [row["source"] for row in manifest["observations"]] == ["cepa", "CepA"][:len(selection)]
    result = operate(active, url, "undo_all", confirm=True).json
    assert len(result["patches"]) == len(selection)
    assert not result["rotation"]["undo"]
    assert active.get(result["dataset_url"]).json["archive_source"] == band.parent.name
    for client, other_url in others:
        assert dataset_url(client) == other_url
        assert client.get(other_url).json["rotation"]["count"] > 0
    assert all(path.read_bytes() == original for path, original in before.items())


def test_native_union_and_export(tree, monkeypatch):
    root, index, band = tree
    other = variant(band / "run/old_123456.fits", "CepA", 1, short=True, DOPP_VTO=2, BUNIT="K")
    third = variant(band / "early.fits", "CepA_HW2", 0)
    refresh(root, index)
    app = create_app(config=config(root, index, (OTHER, KEY, THIRD)))
    client = app.test_client()
    with monkeypatch.context() as patch:
        patch.setattr(archive.ArchiveFile, "_open", lambda *_: pytest.fail("Archive read while browsing"))
        page = client.get("/archive").text
        assert page.count('name="source"') == 1 and 'id="object-filter"' in page
    assert open_request(client, [OTHER, THIRD, KEY]).status_code == 200
    url = dataset_url(client)
    manifest = client.get(url).json
    assert manifest["archive_source"] == band.parent.name
    rows = manifest["observations"]
    assert [r["filename"] for r in rows] == ["early.fits", "b.fits", other.name]
    assert [r["source"] for r in rows] == ["CepA_HW2", "cepa", "CepA"]
    assert rows[-1]["mjd"] == rows[-2]["mjd"] and len({r["id"] for r in rows}) == 3
    paths = [third, band / "b.fits", other]
    spectra = [FitsSpectrum(str(p)) for p in paths]
    assert [r["mjd"] for r in rows] == [s.mjd for s in spectra]
    for row in rows:
        science = read_science(client, row["spectrum_url"])
        assert science["metadata"]["OBJECT"] == row["source"]
    for pol, field in SAMPLE_ARRAYS.items():
        with client.get(manifest["dynamic_url"], query_string={"layout": "native", "pol": pol}) as response:
            data = decode(response)["data"]
        assert list(data["channel_counts"]) == [2048, 2048, 1024]
        assert "K (1), undeclared (2)" in data["warnings"][0] and data["amplitude_unit"]["unit"] is None
        expected = np.concatenate([getattr(s, field) for s in spectra])
        np.testing.assert_array_equal(data["velocity"], np.concatenate([s.velocity_table for s in spectra]))
        np.testing.assert_array_equal(np.isnan(data["amplitude"]), np.isnan(expected))
        np.testing.assert_array_equal(data["amplitude"], expected)
    bounds = dict(first=rows[0]["id"], last=rows[-1]["id"])
    assert read_science(client, manifest["diagnostics_url"], query_string=bounds)["mjd"] == [s.mjd for s in spectra]
    high = max(s.velocity_table[-1] for s in spectra) + 10
    missing = read_science(client, manifest["light_curve_url"], query_string=dict(layout="native", velocity=high))
    assert np.isnan(missing["amplitude"]["I"]).all() and np.isnan(missing["native_channel"]).all()
    for endpoint, query in [("velocity_average_url", dict(velocity_min=-1, velocity_max=1)),
                            ("light_curve_url", dict(layout="native", velocity=0))]:
        assert read_science(client, manifest[endpoint], query_string=query)["observation_ids"] == [r["id"] for r in rows]

    direct = create_app(config={"TESTING": True}).test_client()
    direct.get("/")
    assert upload(direct, *paths).status_code == 303
    reference = direct.get(dataset_url(direct)).json

    def export(c, dataset, i):
        with c.post(dataset["export_urls"]["spectrum"],
                    json={"selection": [dataset["observations"][i]["id"]], "format": "csv"}) as response:
            assert response.status_code == 200
            return response.data

    for i in range(len(rows)):
        assert export(client, manifest, i) == export(direct, reference, i)


def test_pinned_and_hidden_aliases(pilot):
    first, second, hidden = entries(pilot)
    a, b, c = [item["dataset_id"] for item in (first, second, hidden)]
    client = create_app(config=pilot).test_client()
    assert c not in client.get("/archive").text
    assert open_request(client, [a, c]).status_code == 404
    approvals = pilot["ARCHIVE_APPROVALS"]
    doc = json.loads(approvals.read_text())
    doc["approvals"].append(dict(dataset_id=c, entry_sha256=digest(hidden), aliases=["Known"], catalogue_ids=["CAT"]))
    approvals.write_text(json.dumps(doc))
    client = create_app(config=pilot).test_client()
    assert "Known" in client.get("/archive").text
    assert open_request(client, [a, b]).status_code == 404
    assert open_request(client, [a, a]).status_code == 404
    assert open_request(client, [a, c]).status_code == 200
    # The unpinned sidecar in the fixture must remain invisible.
    assert len(client.get(dataset_url(client)).json["observations"]) == 3
    assert not client.get(dataset_url(client) + "/archive-flags").json["writable"]


def test_cross_folder_same_object_and_overlapping_pins(pilot):
    manifest = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(manifest.read_text())
    first, _, hidden = doc["datasets"]
    hidden["object"] = first["object"]
    hidden["observations"][0]["path"] = "elsewhere/m_band/c.fits"
    a, b = first["dataset_id"], hidden["dataset_id"]
    for path, code in [("elsewhere/m_band/c.fits", 404), (first["observations"][0]["path"], 409)]:
        hidden["observations"][0]["path"] = path
        manifest.write_text(json.dumps(doc))
        pilot["ARCHIVE_APPROVALS"].write_text(json.dumps(dict(schema="rt4-archive-approvals-v1", approvals=[
            dict(dataset_id=d["dataset_id"], entry_sha256=digest(d)) for d in (first, hidden)])))
        client = create_app(config=pilot).test_client()
        client.get("/archive")
        assert open_request(client, [a, b]).status_code == code


def test_allowlist_transition_and_shared_flags(tree, policy):
    root, index, band = tree
    registry, save = policy
    registry[X]["sub_cat"] = "m_band"
    save()
    variant(band / "c.fits", "CepA", 2)
    variant(band / "d.fits", "CepA_HW2", 3)
    variant(band / "x.fits", "cepa", 4, **X_CARDS)
    file = band / "flagged_obs.dat"
    original = b"# keep\r\na.fits\nc.fits\nx.fits\nmissing.fits\n"
    file.write_bytes(original)
    refresh(root, index)
    limited = create_app(config=config(root, index, (KEY, THIRD))).test_client()
    text = limited.get("/archive").text
    assert OTHER not in text and X_KEY not in text
    assert open_request(limited, [KEY, OTHER]).status_code == 404
    app = operator(tree)
    user = Session(app, [KEY, THIRD])
    assert [row["filename"] for row in user.flags()["observations"] if row["excluded"]] == ["a.fits"]
    assert open_request(user.client, [KEY, X_KEY], revision=user.url.split("/")[-1]).status_code == 404
    assert Session(app, [KEY, OTHER, THIRD]).flags()["count"] == 2
    user.edit(1)
    assert file.read_bytes() == original
    assert user.apply().status_code == 200
    assert file.read_bytes() == b"# keep\r\nc.fits\nx.fits\nmissing.fits\nb.fits\n"
    assert Session(app, [KEY, OTHER, THIRD]).flags()["count"] == 2
    assert Session(app, KEY).flags()["count"] == 1
    assert document(index)["datasets"][OTHER]["excluded_count"] == 1
    assert document(index)["datasets"][X_KEY]["excluded_count"] == 1
    assert not refresh(root, index)["published"]


@pytest.mark.parametrize("interrupt", [False, True])
def test_separate_lists_same_basename(tree, monkeypatch, interrupt):
    root, index, band = tree
    left, right = band / "left", band / "right"
    left.mkdir()
    for path in band.glob("*.*"):
        path.rename(left / path.name)
    variant(right / "a.fits", "CepA", 2)
    variant(right / "b.fits", "CepA", 3)
    a, b = left / "flagged_obs.dat", right / "flagged_obs.dat"
    b.write_bytes(b"# original\r\nb.fits\n")
    refresh(root, index)
    app = operator(tree)
    user = Session(app, [KEY, OTHER])
    assert user.flags()["scopes"] == 2
    assert [r["archived"] for r in user.flags()["observations"]] == [True, False, False, True]
    user.edit(1, 2)
    if interrupt:
        write = archive_write.atomic_bytes
        calls = []

        def crash(*args):
            write(*args)
            if args[1] == "flagged_obs.dat":
                calls.append(1)
                raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            patch.setattr(archive_write, "atomic_bytes", crash)
            with pytest.raises(KeyboardInterrupt):
                user.apply()
        assert calls == [1] and archive_write.journal_path(index).exists()
        assert Session(app, [KEY, OTHER]).flags()["count"] == 2
        assert (a.read_bytes(), b.read_bytes()) == (b"a.fits\n", b"# original\r\nb.fits\n")
    else:
        stale = Session(app, [KEY, OTHER])
        assert user.apply().status_code == 200
        assert (a.read_bytes(), b.read_bytes()) == (b"b.fits\n", b"# original\r\na.fits\n")
        assert [r["archived"] for r in Session(app, [KEY, OTHER]).flags()["observations"]] == [False, True, True, False]
        stale.edit()
        assert stale.apply().status_code == 409
        user.edit(2)
        assert user.apply().status_code == 200
        assert (a.read_bytes(), b.read_bytes()) == (b"", b"# original\r\na.fits\n")
    assert not archive_write.journal_path(index).exists()


@pytest.mark.parametrize("problem", ["units", "frame", "frequency", "limit", "missing"])
def test_union_compatibility_and_atomic_replacement(tree, problem):
    root, index, band = tree
    extra = {}
    if problem == "units":
        with fits.open(band / "b.fits", mode="update") as hdus:
            hdus[1].header.update(TUNIT1="K", TUNIT2="K")
        extra = dict(TUNIT1="Jy", TUNIT2="Jy")
    elif problem == "frame":
        extra = dict(SPECSYS="BARYCENT")
    elif problem == "frequency":
        extra = dict(FREQ=6668520000, RESTFRQ=6668520000)
    path = variant(band / "c.fits", "CepA", 2, **extra)
    refresh(root, index)
    app = operator(tree, FITS_MAX_FILES=2 if problem == "limit" else None)
    user = Session(app)
    before = user.client.get(user.url).json
    if problem == "missing":
        path.unlink()
    response = open_request(user.client, [KEY, OTHER], revision=before["revision"])
    if problem == "frequency":
        # Both OBJECT aliases resolve to one transition despite different REST.
        assert response.status_code == 200
        active = app.extensions["workspaces"].current(user.owner, None)
        after = user.client.get(f"/api/datasets/{active.dataset.id}/revisions/{active.revision}").json
        assert {o["rest_frequency_hz"] for o in after["observations"]} == {6668518070, 6668520000}
        assert len(read_science(user.client, after["dynamic_url"] + "?layout=native")["mjd"]) == 2
        return
    assert response.status_code == {"limit": 413, "missing": 409}.get(problem, 422)
    assert user.client.get(user.url).json == before
    if problem == "units":
        assert "amplitude-unit" in response.text and len(Session(app, OTHER).ids) == 1


def test_refresh_import_and_replace_preserve_original_identity(tree, tmp_path):
    root, index, band = tree
    app = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=True)
    try:
        assert OTHER not in app.test_client().get("/").text
        alias = variant(band / "alias.fits", "CepA", 0)
        assert refresh(root, index)["scanned"] == 1
        old = Session(app, [KEY, OTHER])
        original = old.client.get(old.url).json
        before = alias.read_bytes()
        user = Client(app)
        wrong = user.add(variant(tmp_path / "wrong.fits", "CepA_HW2", 0), "alias.fits")
        assert user.review()[0]["status"] != "Replacement available"
        assert user.confirm(wrong, confirm="replace").status_code == 422
        user.remove("/files/" + wrong)
        change = variant(tmp_path / "next.fits", "CepA", 0, CALIB=6)
        replacement = user.add(change)
        added = user.add(variant(tmp_path / "more.fits", "CepA", 4))
        assert [r["status"] for r in user.review()] == ["Replacement available", "Ready"]
        assert user.confirm(replacement, confirm="replace").status_code == 200
        user.review()
        assert user.confirm(added).status_code == 200
        assert (band / "a.fits").read_bytes() == SAMPLES[0].read_bytes()
        assert alias.read_bytes() == change.read_bytes()
        saved, = index.parent.glob("index.zip.versions/*/*.fits")
        assert sha256(saved.read_bytes()).digest() == sha256(before).digest()
        assert old.client.get(old.url).json == original
        assert len(Session(app, [KEY, OTHER]).ids) == 4
    finally:
        app.extensions["imports"].close()


def test_collected_trace_periodicity(tree):
    from test_periodicity import search_request, session_headers, snapshot

    root, index, band = tree
    for i in range(1, len(SAMPLES)):
        variant(band / f"epoch-{i}.fits", "CepA", i)
    refresh(root, index)
    user = Session(operator(tree), [OTHER, KEY])
    manifest = user.client.get(user.url).json
    velocity = float(user.dataset._spectra[0].velocity_table[1245])
    curve = read_science(user.client, manifest["light_curve_url"], query_string=dict(layout="native", velocity=velocity))
    request = snapshot(manifest, curve["amplitude"]["LHC"], curve["rms"]["LHC"], {"velocity": velocity})
    headers = session_headers(user.client)
    url = manifest["periodicity_url"]
    opened = user.client.post(url, json=request, headers=headers)
    assert opened.status_code == 200
    with user.client.post(f"{url}/{opened.json['snapshot_id']}/search", json=search_request(), headers=headers) as response:
        result = decode(response)["data"]
    assert request["mjd"][0] == request["mjd"][1]
    assert result["rejected"] == [dict(source_index=1, reason="duplicate_mjd", duplicate_of=0)]
    assert len(result["used_index"]) == len(request["mjd"]) - 1


def test_bad_samples_stay_in_review_while_filename_disagreements_load(tree):
    root, index, band = tree
    path = variant(band / "bad.fits", "CepA")
    with fits.open(path, mode="update") as hdus:
        hdus[1].data["Pol 1"][300] = np.nan
    variant(band / "unexpected_123456.fits", "CepA")
    stats = refresh(root, index)
    assert stats["review_files"] == 1 and stats["candidate_files"] == 3
    rejected, = document(index, "review")["files"]
    assert rejected["path"].endswith("/bad.fits")
    recovered, = document(index, "datasets/" + OTHER)["observations"]
    assert recovered["path"].endswith("/unexpected_123456.fits")
