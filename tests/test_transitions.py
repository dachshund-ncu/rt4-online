"""Registry policy, live generations and transactions on disposable archives."""

import json
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from rt4_online import archive, archive_import, archive_live, create_app
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
from rt4_online.transitions import RegistryError, load_registry, published_registry, registry_path
from test_archive import open_request
from test_archive_import import Client, app, groups
from test_archive_live import KEY, document, tree
from test_archive_write import Session, pilot_app
from test_viewer import SAMPLES, amended


M, X = "CH3OH 6668", "CH3OH 12178"
X_KEY = dataset_id("cepa", X)
X_CARDS = dict(MOLECULE=X, FREQ=12178595000, RESTFRQ=12178595000)


@pytest.fixture
def policy(tmp_path, monkeypatch):
    # Historical operator policy, independent of the installed archive configuration.
    document = {
        M: dict(sub_cat="m_band", frequency_range=[6668518000, 6668518070],
                accepted_frequencies=[6668518000, 6668518070], legacy_frequencies=[6668518070]),
        X: dict(sub_cat="x_band", frequency_range=[12178595000, 12178595000]),
    }
    path = tmp_path / "transitions.yaml"
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(path))

    def apply():
        path.write_text(yaml.safe_dump(document))

    apply()
    return document, apply


@pytest.mark.parametrize("bad,field", [
    ("{}", "nonempty"),
    ("'': {}", "transition name"),
    ("' CH3OH 6668': {}", "transition name"),
    ("'CH3OH 6668': {}\n'CH3OH 6668': {}", "duplicate"),
    ("'CH3OH 6668': {sub_cat: m_band, sub_cat: x_band}", "sub_cat"),
    ("'CH3OH 6668': {sub_cat: m_band}", "frequency_range"),
    ("'CH3OH 6668': {frequency_range: [6668518000, 6668518070]}", "sub_cat"),
    ("'CH3OH 6668': !!python/object/apply:os.getcwd []", "constructor"),
])
def test_bad_documents(tmp_path, bad, field):
    path = tmp_path / "transitions.yaml"
    path.write_text(bad)
    with pytest.raises(RegistryError, match=field):
        load_registry(path)


@pytest.mark.parametrize("field,value", [
    *(("sub_cat", v) for v in ("", ".", "..", "../m_band", "/m_band", "m/band", "m\\band",
                                "m band", "m_band ", "M_band", "m__band", None, True, "m" * 256)),
    *(("frequency_range", v) for v in (None, [], [True, 6668518070], ["6668518000", 6668518070],
                                       [0, 6668518070], [-1, 6668518070], [float("nan"), 6668518070],
                                       [6668518070, float("inf")], [6668518070], [6668518070, 6668518000])),
    ("extra", True), ("legacy_frequencies", None), ("accepted_frequencies", []),
    ("legacy_frequencies", [6668518035]), ("legacy_frequencies", [12178595000]),
    ("accepted_frequencies", [6668518000, 6668518000]), ("accepted_frequencies", 6668518000),
    ("accepted_frequencies", [12178595000]),
])
def test_bad_fields(policy, field, value):
    data, apply = policy
    data[M][field] = value
    apply()
    with pytest.raises(RegistryError, match=M + ".*" + field):
        load_registry()


def test_canonical_immutable_snapshot(policy, monkeypatch, tmp_path):
    data, apply = policy
    original = load_registry()
    data[M]["accepted_frequencies"].reverse()
    data[M]["frequency_range"][0] = 6668518000.0
    apply()
    monkeypatch.chdir(tmp_path)
    assert original.digest == load_registry().digest
    with pytest.raises(TypeError):
        original.lines[M] = None
    with pytest.raises(AttributeError):
        original.lines[M].sub_cat = "changed"
    assert original.document()[M]["accepted_frequencies"][0] == 6668518000
    with pytest.raises(RegistryError, match="digest"):
        published_registry(dict(transitions=data, transition_digest="wrong"))


def test_reclassify_range_legacy_and_directory_without_decoding(policy, tree, monkeypatch):
    data, apply = policy
    root, index, band = tree
    amended(band, "intermediate.fits", FREQ=6668518035, RESTFRQ=6668518035)
    amended(band, "polar.fits", FREQ1=6668518070, FREQ2=6668518070)
    amended(band, "conflict.fits", RESTFREQ=12178595000)
    amended(band, "grid.fits", **{"HIERARCH GRIDMATCH": False})
    assert refresh(root, index)["candidate_files"] == 2
    review = {Path(r["path"]).name: str(r["reasons"]) for r in document(index, "review")["files"]}
    assert "discrete" in review["intermediate.fits"]
    assert "legacy" in review["polar.fits"]
    assert "RESTFREQ" in review["conflict.fits"]
    assert "grid conflict" in review["grid.fits"]
    monkeypatch.setattr(archive_live, "read_observation", lambda *a, **k: pytest.fail("Decoded cached spectrum"))
    rule = data[M]
    del rule["legacy_frequencies"]
    apply()
    assert refresh(root, index)["candidate_files"] == 3
    del rule["accepted_frequencies"]
    apply()
    assert refresh(root, index)["candidate_files"] == 4
    rule["frequency_range"][1] = 6668518000
    apply()
    assert refresh(root, index)["candidate_files"] == 0
    assert "outside configured range" in str(document(index, "review"))
    rule["frequency_range"][1] = 6668518070
    rule["sub_cat"] = "custom_band"
    apply()
    assert refresh(root, index)["candidate_files"] == 0
    assert "Expected custom_band" in str(document(index, "review"))
    assert len(list(band.glob("*.fits"))) == 6 and not band.with_name("custom_band").exists()


def test_config_only_shared_band_flags_and_retained_open_session(tree, policy):
    root, index, band = tree
    data, apply = policy
    rule = data.pop(X)
    apply()
    original = amended(band, "first.fits", **X_CARDS)
    amended(band, "next.fits", **X_CARDS)
    flags = band / "flagged_obs.dat"
    flags.write_bytes(b"a.fits\nfirst.fits\nhistorical.fits\n")
    assert refresh(root, index)["candidate_files"] == 2
    assert "outside configured ranges" in str(document(index, "review"))
    site = pilot_app(tree, ARCHIVE_ALLOW_FLAG_WRITES=True)
    data[X] = dict(rule, sub_cat="m_band")
    apply()
    stats = refresh(root, index)
    assert stats["datasets"] == 2 and stats["reused"] == 4 and stats["scanned"] == 0
    first = Session(site)
    second = Session(site, X_KEY)
    assert first.flags()["count"] == second.flags()["count"] == 1
    assert [o["filename"] for o in second.client.get(second.url).json["observations"]] == ["next.fits"]
    assert [o["filename"] for o in first.client.get(first.url).json["observations"]] == ["b.fits"]
    first.edit()
    assert first.apply().status_code == 200
    assert flags.read_bytes() == b"first.fits\nhistorical.fits\n"
    assert Session(site, X_KEY).flags()["count"] == 1
    assert document(index)["transition_digest"] == load_registry().digest
    stored = second.client.get(second.url).json
    del data[X]
    apply()
    assert refresh(root, index)["candidate_files"] == 2
    client = site.test_client()
    assert X_KEY not in client.get("/").text and open_request(client, X_KEY).status_code == 404
    assert second.client.get(second.url).json == stored
    assert original.exists() and flags.read_bytes() == b"first.fits\nhistorical.fits\n"


def test_invalid_refresh_and_cold_start(policy, tree):
    root, index, _ = tree
    data, apply = policy
    client = pilot_app(tree).test_client()
    before = index.read_bytes()
    registry_path().write_text("'CH3OH 6668': {sub_cat: /bad}")
    with pytest.raises(RegistryError, match=M):
        refresh(root, index)
    assert index.read_bytes() == before and KEY in client.get("/").text
    with pytest.raises(archive.ArchiveConfigError, match="transition registry"):
        pilot_app(tree)
    assert create_app(initial_fits=SAMPLES[:1]).test_client().get("/").status_code == 200
    data[M]["sub_cat"] = "custom_band"
    apply()
    assert refresh(root, index)["published"] and KEY not in client.get("/").text


def test_edit_during_refresh_preserves_zip(tree, policy, monkeypatch):
    root, index, band = tree
    original = index.read_bytes()
    data, apply = policy
    publish = archive_live.publish

    def change(*args):
        publish(*args)
        del data[M]
        apply()

    monkeypatch.setattr(archive_live, "publish", change)
    amended(band)
    with pytest.raises(archive.ArchiveConfigError, match="registry changed"):
        refresh(root, index)
    assert index.read_bytes() == original


def test_legacy_cache_migrates_in_place(tree):
    root, index, _ = tree
    with ZipFile(index) as zipped:
        files = {path: zipped.read(path) for path in zipped.namelist()}
    info, cache = (json.loads(files[k]) for k in ("index.json", "cache.json"))
    del info["transitions"], info["transition_digest"]
    for entry in cache.values():
        entry["row"]["reasons"].append("Unrecognized MOLECULE transition")
    with ZipFile(index, "w") as zipped:
        zipped.writestr("index.json", json.dumps(info))
        zipped.writestr("cache.json", json.dumps(cache))
    stats = refresh(root, index)
    assert stats["published"] and stats["reused"] == stats["candidate_files"] == 2
    assert not stats["modified"] and document(index)["datasets"] == info["datasets"]
    assert published_registry(document(index)) == load_registry()
    assert not refresh(root, index)["published"]


def test_staged_observation_reclassified_and_confirmation_bound_to_policy(app, tree, policy, tmp_path):
    root, index, band = tree
    data, apply = policy
    rule = data.pop(X)
    apply()
    refresh(root, index)
    user = Client(app)
    path = amended(tmp_path, "incoming.fits", **X_CARDS)
    key = user.add(path)
    unknown, = user.review()
    assert unknown["status"] == "Requires review" and "outside configured ranges" in unknown["blockers"][0]
    data[X] = rule
    apply()
    refresh(root, index)
    rows, proposals = groups(user)
    assert rows[0]["status"] == "New band"
    names = {X_KEY: proposals[X_KEY]["name"]}
    data[X]["sub_cat"] = "m_band"
    apply()
    assert user.confirm(key, sources=names).status_code == 409
    assert not band.with_name("x_band").exists()
    refresh(root, index)
    assert user.confirm(key, sources=names).status_code == 409
    row, = user.review()
    assert row["status"] == "Ready" and row["warnings"] and not row["blockers"]
    assert user.confirm(key).status_code == 200
    assert (band / path.name).read_bytes() == path.read_bytes()
    assert set(document(index)["datasets"]) == {KEY, X_KEY}


def test_new_source_one_shared_list_and_recovery_under_original_registry(app, tree, policy, tmp_path, monkeypatch):
    root, index, _ = tree
    data, apply = policy
    data[X]["sub_cat"] = data[M]["sub_cat"] = "shared_band"
    apply()
    refresh(root, index)
    user = Client(app)
    ids = [user.add(amended(tmp_path, filename, OBJECT="new", **cards))
           for filename, cards in (("m.fits", {}), ("x.fits", X_CARDS))]
    sidecar = tmp_path / "flagged_obs.dat"
    sidecar.write_bytes(b"x.fits\nold.fits\n")
    flag = user.add(sidecar)
    _, proposals = groups(user)
    names = {key: "107.29+5.64" for key in proposals}
    rows, _ = groups(user, names)
    assert len(names) == 2 and all(r["band"] == "SHARED" for r in rows)

    def fail(*args):
        raise OSError("no space")

    with monkeypatch.context() as patch:
        patch.setattr(archive_live, "publish", fail)
        assert user.confirm(*ids, sources=names, flags={flag: next(iter(names))}).status_code == 503
    assert archive_import.pending_path(index).exists()
    del data[X]
    apply()
    with archive_live.publication_lock(root, index):
        assert document(index)["datasets"].keys() == names.keys()
        assert document(index)["transition_digest"] != load_registry().digest
    assert not archive_import.pending_path(index).exists()
    assert refresh(root, index)["candidate_files"] == 1
    folder = root / "107.29+5.64/shared_band"
    assert (folder / sidecar.name).read_bytes() == sidecar.read_bytes()
    assert (folder / "x.fits").exists() and (folder / "m.fits").exists()


def test_pending_policy_edit_blocks_publication_until_refreshed(policy, tree, app):
    root, index, band = tree
    data, apply = policy
    flags = Session(app)
    flags.edit()
    user = Client(app)
    key = user.add(SAMPLES[2], "more.fits")
    user.review()
    before = index.read_bytes()
    registry_path().write_text("invalid")
    assert user.confirm(key).status_code == 409
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    del data[M]
    apply()
    assert flags.apply().status_code == 409
    assert user.confirm(key).status_code == 409
    assert not (band / "more.fits").exists() and index.read_bytes() == before
    assert refresh(root, index)["published"]
    row, = user.review()
    assert row["status"] == "Requires review" and "outside configured ranges" in row["blockers"][0]
    assert flags.apply().status_code == 409


def test_new_source_rejects_competing_lists_for_two_transitions_in_one_band(app, tree, policy, tmp_path):
    root, index, _ = tree
    data, apply = policy
    data[X]["sub_cat"] = "m_band"
    apply()
    refresh(root, index)
    user = Client(app)
    ids = [user.add(amended(tmp_path, filename, OBJECT="new", **cards))
           for filename, cards in (("m.fits", {}), ("x.fits", X_CARDS))]
    sidecar = tmp_path / "flagged_obs.dat"
    sidecar.write_bytes(b"x.fits\n")
    lists = [user.add(sidecar), user.add(sidecar)]
    _, proposals = groups(user)
    names = {key: "107.29+5.64" for key in proposals}
    groups(user, names)
    assert user.confirm(*ids, sources=names, flags=dict(zip(lists, names, strict=True))).status_code == 422
    assert not (root / "107.29+5.64").exists()


@pytest.mark.parametrize("label,band,low,nominal,high", [
    (M, "m_band", 6652518000, 6668518000, 6684518000),
    (X, "x_band", 12162595000, 12178595000, 12194595000),
    ("H2O 22235", "k_band", 22219080000, 22235080000, 22251080000),
])
def test_shipped_ranges(tmp_path, monkeypatch, label, band, low, nominal, high):
    monkeypatch.delenv("RT4_ARCHIVE_TRANSITIONS_FILE", raising=False)
    assert load_registry().document()[label] == dict(sub_cat=band, frequency_range=[low, high])
    root = tmp_path / "input"
    folder = root / "109.871+2.114" / band
    folder.mkdir(parents=True)
    index = tmp_path / "index.zip"
    valid = [low, nominal, nominal + 35, nominal + 70, high]
    if label == M:
        valid.append(6668519000)
    for hz in valid + [low - 1, high + 1]:
        amended(folder, f"{hz}.fits", MOLECULE=label, FREQ=hz, RESTFRQ=hz, FREQ1=hz, FREQ2=hz)
    for name, text in (("case", label.lower()), ("unknown", "OH 1665")):
        amended(folder, name + ".fits", MOLECULE=text, FREQ=nominal, RESTFRQ=nominal)
    bad = {
        "conflict": (dict(RESTFREQ=nominal + 1000), "RESTFREQ"),
        "one": (dict(FREQ1=nominal), "Incomplete"),
        "two": (dict(FREQ2=nominal), "Incomplete"),
        "grid": ({"HIERARCH GRIDMATCH": False}, "grid conflict"),
    }
    for name, (change, _) in bad.items():
        amended(folder, name + ".fits", **(dict(MOLECULE=label, FREQ=nominal, RESTFRQ=nominal) | change))
    assert refresh(root, index)["candidate_files"] == len(valid) + 2
    entry = document(index, "datasets/" + dataset_id("cepa", label))
    assert {r["header"]["MOLECULE"] for r in entry["observations"] if r.get("warnings")} == {
        label.lower(), "OH 1665"}
    review = {Path(r["path"]).stem: str(r["reasons"]) for r in document(index, "review")["files"]}
    for hz in (low - 1, high + 1):
        assert "outside configured range" in review[str(hz)]
    for name, (_, reason) in bad.items():
        assert reason in review[name]
