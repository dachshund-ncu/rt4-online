"""Approval and admission checks on disposable reduced FITS and manifests."""

from hashlib import sha256
import json
from shutil import copyfile

from astropy.io import fits
import pytest

from rt4_online import archive, create_app
from rt4_online.archive_pilot import run
from test_viewer import SAMPLES, dataset_url, upload


def digest(entry):
    # Independent reference for the original pilot pin.
    return sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def entries(config):
    return json.loads(config["ARCHIVE_MANIFEST"].read_text())["datasets"]


@pytest.fixture
def pilot(tmp_path):
    return pinned_archive(tmp_path)


def pinned_archive(tmp_path):
    root = tmp_path / "readonly"
    band = root / "example" / "m_band"
    other = root / "another" / "x_band"
    band.mkdir(parents=True)
    other.mkdir(parents=True)
    for name, label, az in (("b.fits", "Alpha", 2), ("a.fits", "Alpha", 1), ("c.fits", "Private", 3)):
        with fits.open(SAMPLES[0]) as hdus:
            hdus[1].header["OBJECT"] = label
            hdus[1].header["AZ"] = az
            hdus.writeto(band / name)
    with fits.open(SAMPLES[0]) as hdus:
        hdus[1].header.update(OBJECT="Beta", MOLECULE="CH3OH 12178", FREQ=12178595000, RESTFRQ=12178595000)
        hdus.writeto(other / "x.fits")
    output = tmp_path / "reports"
    run(root, output)
    # A legacy snapshot must ignore even a matching sidecar on disk.
    (band / "flagged_obs.dat").write_text("a.fits\n")
    config = dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_MANIFEST=output / "manifest.json",
                  ARCHIVE_APPROVALS=tmp_path / "approvals.json")
    first, second, hidden = entries(config)
    assert [d["object"] for d in (first, second, hidden)] == ["Alpha", "Beta", "Private"]
    config["ARCHIVE_APPROVALS"].write_text(json.dumps({
        "schema": "rt4-archive-approvals-v1",
        "approvals": [
            {"dataset_id": second["dataset_id"], "entry_sha256": digest(second)},
            {"dataset_id": first["dataset_id"], "entry_sha256": digest(first), "display_label": "<Demo>"},
        ],
    }))
    (band / "extra.fits").write_bytes(b"unlisted")
    return config


def open_request(client, dataset_id, **changes):
    with client.session_transaction() as session:
        form = dict(csrf=session["csrf"], revision="", dataset_id=dataset_id)
    return client.post("/archive/open", data={**form, **changes})


def test_disabled_and_incomplete_archive():
    client = create_app().test_client()
    page = client.get("/").data
    assert b'open-archive' not in page and b'archive.js' not in page
    assert client.get("/archive").status_code == 404
    assert open_request(client, "unknown").status_code == 404
    assert upload(client, SAMPLES[0]).status_code == 303
    with pytest.raises(archive.ArchiveConfigError, match="together"):
        create_app(config={"ARCHIVE_ROOT": SAMPLES[0].parent})


def test_catalogue_and_open_share_the_approvals(pilot):
    first, second, hidden = [d["dataset_id"] for d in entries(pilot)]
    app = create_app(config=pilot)
    client = app.test_client()
    viewer = client.get("/").text
    assert 'href="/archive"' in viewer and 'archive-dialog' not in viewer and first not in viewer
    page = client.get("/archive").text
    assert "Open in RT4SV++ Online" in page and "upload-form" not in page
    assert page.index(second) < page.index(first)
    assert "<strong>Beta</strong>" in page and "CH3OH 12178" in page and "1 manifest observation" in page
    assert "&lt;Demo&gt;" in page and "Alpha · CH3OH 6668" in page and "2 manifest observations" in page
    assert "example/m_band" not in page and "another/x_band" not in page
    assert str(pilot["ARCHIVE_ROOT"]) not in page and hidden not in page and "Private" not in page
    assert open_request(client, hidden).status_code == 404
    assert open_request(client, [first, second]).status_code == 404
    assert open_request(client, first, csrf="wrong").status_code == 403
    assert open_request(client, first, revision="stale").status_code == 409
    assert client.post("/archive/open", json={"dataset_id": first}).status_code == 415
    assert open_request(client, first).json == {"location": "/"}
    url = dataset_url(client)
    observations = client.get(url).json["observations"]
    assert [r["filename"] for r in observations] == ["a.fits", "b.fits"]
    assert [r["source"] for r in observations] == ["Alpha", "Alpha"]
    assert observations[0]["mjd"] == observations[1]["mjd"]
    assert observations[0]["id"] != observations[1]["id"]
    assert str(pilot["ARCHIVE_ROOT"]) not in client.get(url).text
    assert app.test_client().get(url).status_code == 404
    assert open_request(client, second).status_code == 409
    revision = url.rsplit("/", 1)[-1]
    assert open_request(client, hidden, revision=revision).status_code == 404
    assert dataset_url(client) == url
    assert open_request(client, second, revision=revision).status_code == 200
    assert dataset_url(client) != url
    item, = client.get(dataset_url(client)).json["observations"]
    assert (item["source"], item["filename"]) == ("Beta", "x.fits")


def test_catalogue_uses_only_recorded_evidence(pilot):
    manifest = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(manifest.read_text())
    entry, other, _ = doc["datasets"]
    rows = entry["observations"]
    for index, row in enumerate(rows):
        row["header"].update(SRC_RA="01h", SRC_DEC=f"{index}d", RADESYS="FK5",
                             EQUINOX=2000, AZ=98765, Z=12345, INSTRUME="<receiver>")
        row["primary"] = {"TELESCOP": "Test dish"}
    rows[0]["primary"].update(SRC_RA="02h", SRC_DEC="2d", RADECSYS="FK4", EQUINOX=1950)
    entry["rest_frequencies_hz"] = [6668518000, 6668518070]
    del other["observations"][0]["header"]
    manifest.write_text(json.dumps(doc))
    path = pilot["ARCHIVE_APPROVALS"]
    pins = json.loads(path.read_text())
    pins["approvals"][0].update(entry_sha256=digest(other))
    pins["approvals"][1].update(entry_sha256=digest(entry), aliases=["<alias>"], catalogue_ids=["CAT 3"])
    path.write_text(json.dumps(pins))
    client = create_app(initial_fits=[SAMPLES[0]], config=pilot).test_client()
    page = client.get("/archive").text
    assert 'name="revision" value=""' in page
    assert "&lt;alias&gt;" in page and "CAT 3" in page and "&lt;receiver&gt;" in page and "Test dish" in page
    assert "Records differ" in page and "Frame FK5" in page and "Equinox 2000" in page
    assert "Dec 0d" in page and "Dec 1d" in page and "Frame FK4" in page and "Equinox 1950" in page
    summaries = page.split("<article", 1)[1]
    assert "98765" not in summaries and "12345" not in summaries
    assert "RA Unavailable" in page and "Dec Unavailable" in page
    assert "6668518000 Hz" in page and "6668518070 Hz" in page
    assert page.index("b.fits") < page.index("a.fits")
    assert "MJD " + str(other["observations"][0]["mjd_utc"]) in page
    assert open_request(client, entry["dataset_id"]).status_code == 200
    current = dataset_url(client)
    assert len(client.get(current).json["observations"]) == 2
    assert current.rsplit("/", 1)[-1] in client.get("/archive").text
    assert dataset_url(client) == current


def test_direct_catalogue_visit_defers_cli_seed(pilot):
    client = create_app(initial_fits=[SAMPLES[0]], config=pilot).test_client()
    assert 'name="revision" value=""' in client.get("/archive").text
    current = dataset_url(client)
    assert client.get(current).json["observations"][0]["filename"] == SAMPLES[0].name
    assert dataset_url(client) == current


def test_manifest_and_approvals_are_cached_and_reads_deferred(pilot, monkeypatch):
    first = entries(pilot)[0]["dataset_id"]
    with monkeypatch.context() as patch:
        def unexpected_open(member):
            pytest.fail(f"Opened {member.filename} before selection")

        patch.setattr(archive.ArchiveFile, "_open", unexpected_open)
        client = create_app(config=pilot).test_client()
        pilot["ARCHIVE_MANIFEST"].unlink()
        pilot["ARCHIVE_APPROVALS"].unlink()
        assert client.get("/").status_code == 200
        assert "a.fits" in client.get("/archive").text
        assert open_request(client, "not-listed").status_code == 404
    assert open_request(client, first).status_code == 200
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("issue", ["missing", "content", "size", "link", "parent-link"])
def test_failed_archive_open_preserves_workspace(pilot, tmp_path, issue):
    band = pilot["ARCHIVE_ROOT"] / "example" / "m_band"
    path = band / "b.fits"
    client = create_app(config=pilot).test_client()
    client.get("/")
    assert upload(client, SAMPLES[0]).status_code == 303
    current = dataset_url(client)
    before = client.get(current).json
    if issue == "missing":
        path.unlink()
    elif issue == "content":
        copyfile(band / "a.fits", path)  # valid FITS of the same size
    elif issue == "size":
        path.write_bytes(b"short")
    elif issue == "link":
        external = path.rename(tmp_path / "outside.fits")
        path.symlink_to(external)
    else:
        external = band.rename(tmp_path / "outside")
        band.symlink_to(external, target_is_directory=True)
    response = open_request(client, entries(pilot)[0]["dataset_id"], revision=current.rsplit("/", 1)[-1])
    assert response.status_code == 409
    assert response.json["error"]["code"] == "archive_member"
    assert str(tmp_path).encode() not in response.data
    if issue == "content":
        assert "SHA-256" in response.json["error"]["message"]
    assert dataset_url(client) == current
    assert client.get(current).json == before
    assert client.get(before["observations"][0]["spectrum_url"]).status_code == 200


@pytest.mark.parametrize("limit", ["FITS_MAX_FILES", "FITS_MAX_BYTES", "FITS_MAX_SAMPLES"])
def test_archive_obeys_load_limits(pilot, limit):
    client = create_app(config={**pilot, limit: 1}).test_client()
    client.get("/")
    assert open_request(client, entries(pilot)[0]["dataset_id"]).status_code == 413
    assert dataset_url(client) == ""


def test_invalid_config_and_documents_fail_at_startup(pilot):
    for changes in ({"ARCHIVE_DATASETS": ["obsolete"]}, {"ARCHIVE_APPROVALS": None},
                    {"ARCHIVE_ROOT": pilot["ARCHIVE_MANIFEST"]}, {"ARCHIVE_MANIFEST": "missing.json"},
                    {"ARCHIVE_APPROVALS": pilot["ARCHIVE_MANIFEST"]}):
        with pytest.raises(archive.ArchiveConfigError):
            create_app(config={**pilot, **changes})
    for key in ("ARCHIVE_MANIFEST", "ARCHIVE_APPROVALS"):
        path = pilot[key]
        original = path.read_text()
        for bad in ("{", "{}", "null", original.replace("-v1", "-v2"),
                    original.replace('"schema":', '"schema":"ignored","schema":')):
            path.write_text(bad)
            with pytest.raises(archive.ArchiveConfigError):
                create_app(config=pilot)
        path.write_text(original)


@pytest.mark.parametrize("issue", ["empty", "duplicate", "missing-id", "missing-digest", "label",
                                   "short", "not-hex", "wrong-type", "extra-field", "aliases", "catalogue_ids"])
def test_malformed_approvals(pilot, issue):
    path = pilot["ARCHIVE_APPROVALS"]
    doc = json.loads(path.read_text())
    approval = doc["approvals"][-1]
    if issue == "empty":
        doc["approvals"].clear()
    elif issue == "duplicate":
        doc["approvals"].append(approval)
    elif issue == "missing-id":
        del approval["dataset_id"]
    elif issue == "missing-digest":
        del approval["entry_sha256"]
    elif issue == "label":
        approval["display_label"] = " "
    elif issue == "aliases":
        approval["aliases"] = "Bad list"
    elif issue == "catalogue_ids":
        approval["catalogue_ids"] = [" "]
    elif issue == "extra-field":
        approval["object"] = "alias"
    else:
        approval["entry_sha256"] = {"short": "a" * 63, "not-hex": "z" * 64, "wrong-type": 123}[issue]
    path.write_text(json.dumps(doc))
    with pytest.raises(archive.ArchiveConfigError, match="(?i)approval|display_label"):
        create_app(config=pilot)


@pytest.mark.parametrize("issue", ["missing", "ambiguous"])
def test_approved_id_must_resolve_once(pilot, issue):
    path = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(path.read_text())
    entry = doc["datasets"][0]
    if issue == "missing":
        doc["datasets"].remove(entry)
    else:
        doc["datasets"].append(entry)
    path.write_text(json.dumps(doc))
    with pytest.raises(archive.ArchiveConfigError, match=entry["dataset_id"]):
        create_app(config=pilot)


@pytest.mark.parametrize("field,value", [
    ("observation_count", 1), ("object", ""), ("transition", None),
    ("sha256", "bad"), ("size_bytes", -1), ("mjd_utc", "unknown"),
])
def test_invalid_candidate_fields_fail_even_with_matching_digest(pilot, field, value):
    path = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(path.read_text())
    entry = doc["datasets"][0]
    target = entry if field in entry else entry["observations"][0]
    target[field] = value
    path.write_text(json.dumps(doc))
    path = pilot["ARCHIVE_APPROVALS"]
    pins = json.loads(path.read_text())
    pins["approvals"][1]["entry_sha256"] = digest(entry)
    path.write_text(json.dumps(pins))
    with pytest.raises(archive.ArchiveConfigError, match=field):
        create_app(config=pilot)


@pytest.mark.parametrize("change", ["membership", "metadata", "order", "file_hash"])
def test_snapshot_changes_require_explicit_reapproval(pilot, change):
    manifest = pilot["ARCHIVE_MANIFEST"]
    approvals = pilot["ARCHIVE_APPROVALS"]
    doc = json.loads(manifest.read_text())
    entry = doc["datasets"][0]
    rows = entry["observations"]
    if change == "membership":
        rows.pop()
        entry["observation_count"] -= 1
    elif change == "metadata":
        entry["review_note"] = "New provenance"
    elif change == "order":
        rows.reverse()  # equal MJD
    else:
        rows[0]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(doc))
    old = approvals.read_bytes()
    with pytest.raises(archive.ArchiveConfigError, match="Snapshot mismatch"):
        create_app(config=pilot)
    assert approvals.read_bytes() == old
    pins = json.loads(old)
    pins["approvals"][1]["entry_sha256"] = digest(entry)
    approvals.write_text(json.dumps(pins))
    client = create_app(config=pilot).test_client()
    client.get("/")
    response = open_request(client, entry["dataset_id"])
    if change == "file_hash":
        assert response.status_code == 409  # an approved pin cannot override file integrity
    else:
        assert response.status_code == 200
        assert [o["filename"] for o in client.get(dataset_url(client)).json["observations"]] == [
            row["path"].split("/")[-1] for row in rows]


def test_unapproved_snapshot_does_not_affect_approval(pilot):
    manifest = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(manifest.read_text())
    hidden = doc["datasets"][-1]
    hidden["observations"] = []
    hidden["object"] = "Alpha"
    manifest.write_text(json.dumps(doc))
    client = create_app(config=pilot).test_client()
    assert hidden["dataset_id"] not in client.get("/archive").text
    assert open_request(client, hidden["dataset_id"]).status_code == 404
    assert open_request(client, doc["datasets"][0]["dataset_id"]).status_code == 200


@pytest.mark.parametrize("path", ["/outside.fits", "dir/../../outside.fits", "../file", "dir\\file"])
def test_reject_unsafe_manifest_path(pilot, path):
    manifest = pilot["ARCHIVE_MANIFEST"]
    doc = json.loads(manifest.read_text())
    doc["datasets"][0]["observations"][0]["path"] = path
    manifest.write_text(json.dumps(doc))
    with pytest.raises(archive.ArchiveConfigError, match="relative path"):
        create_app(config=pilot)


def test_inspect_is_read_only(pilot, capsys):
    entry = entries(pilot)[0]
    files = [pilot["ARCHIVE_MANIFEST"], pilot["ARCHIVE_APPROVALS"]]
    before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]
    args = ["--manifest", str(files[0]), "--dataset-id", entry["dataset_id"]]
    archive.inspect_main(args)
    assert json.loads(capsys.readouterr().out)["entry_sha256"] == digest(entry)
    archive.inspect_main([*args, "--full"])
    assert json.loads(capsys.readouterr().out) == entry
    assert before == [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]


def test_integrated_pinned_uses_existing_sessions_and_viewer_routes(pilot, tmp_path):
    with pytest.raises(archive.ArchiveConfigError, match="requires a live or pinned archive"):
        create_app(config={"INTEGRATED": True})
    with pytest.raises(archive.ArchiveConfigError, match="boolean"):
        create_app(config={"INTEGRATED": "false"})
    app = create_app(initial_fits=[SAMPLES[0]], config={
        **pilot, "INTEGRATED": True, "SSDDR_CALIBRATION_REFRESH": False,
        "SSDDR_WORKSPACE_DIR": tmp_path / "work", "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "cache",
    })
    client = app.test_client()
    landing = client.get("/")
    assert 'id="archive"' in landing.text and 'id="applications"' in landing.text
    assert landing.text.count('class="app-header"') == landing.text.count('id="theme-select"') == 1
    assert landing.text.count("Source directory unavailable") == 2
    assert 'data-url="/viewer"' in landing.text and 'data-url="/ssddr/"' in landing.text
    assert 'name="revision" value=""' in landing.text
    with client.session_transaction() as session:
        assert session["seed_pending"]
        csrf = session["csrf"]
    reducer = client.get("/ssddr/")
    assert 'action="/ssddr/review"' in reducer.text and 'src="/ssddr/static/review.js"' in reducer.text
    assert client.get("/ssddr/static/review.js").status_code == 200
    assert client.post("/ssddr/review/uploads", headers={"X-CSRF-Token": csrf}).status_code == 403
    assert client.get("/review").status_code == 404
    first, _, hidden = entries(pilot)
    assert open_request(client, hidden["dataset_id"]).status_code == 404
    assert open_request(client, first["dataset_id"]).json == {"location": "/viewer"}
    viewer = client.get("/viewer").text
    for frame in (viewer, reducer.text):
        assert 'class="app-header"' not in frame and 'id="theme-select"' not in frame
        assert "theme.js" in frame and "logo-umk-en.png" not in frame
    url = viewer.split('data-dataset-url="')[1].split('"')[0]
    assert [r["filename"] for r in client.get(url).json["observations"]] == ["a.fits", "b.fits"]
    revision = url.rsplit("/", 1)[-1]
    assert revision in client.get("/").text
    assert client.post("/close_dataset", data={"revision": revision, "csrf": csrf}).location == "/viewer"
    assert upload(client, SAMPLES[0], revision="").location == "/viewer"
    assert 'data-dataset-url="/api/' in client.get("/viewer").text
    assert client.get("/ssddr/").text == reducer.text


def test_directory_grouping_is_numeric_and_keeps_unresolved_snapshots_separate(pilot):
    from dataclasses import replace
    from pathlib import Path

    choice = next(iter(archive.configured_archive(pilot).values()))

    def paths(*names):
        return replace(choice, members=tuple(replace(choice.members[0], path=Path(name)) for name in names))

    choices = {
        "later": paths("10-0.1/m_band/a.fits"),
        "mixed": paths("2-3/m_band/a.fits", "10-0.1/m_band/b.fits"),
        "tie": paths("G2.0-3/x_band/a.fits"),
        "north": paths("2+1/k_band/a.fits"),
        "south": paths("2-12/m_band/a.fits"),
        "unknown": paths("other/m_band/a.fits"),
        "flat": paths("a.fits"),
        "x": paths("2-3/x_band/a.fits"),
        "m1": paths("2-3/m_band/a.fits", "2-3/m_band/nested/b.fits"),
        "m2": paths("2-3/m_band/c.fits"),
        "unclear": paths("2-3/m_band/a.fits", "2-3/x_band/b.fits"),
    }
    assert archive.catalogue_sources(choices) == [
        ("2-12", [("M", "south")]),
        ("2-3", [("M", "m1"), ("M", "m2"), ("X", "x"), (None, "unclear")]),
        ("G2.0-3", [("X", "tie")]),
        ("2+1", [("K", "north")]),
        ("10-0.1", [("M", "later")]),
        (None, [("M", "mixed")]), (None, [("M", "unknown")]), (None, [(None, "flat")]),
    ]
