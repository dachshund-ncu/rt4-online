"""Registry policy, live generations and transactions on disposable archives."""

from itertools import combinations
import json
from pathlib import Path
from zipfile import ZipFile

from astropy.io import fits
from ncu_salsa_rt4 import load_transition_registry
import pytest
import yaml

from rt4_online import archive, archive_import, archive_live, archive_pilot, create_app
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
from rt4_online.transitions import RegistryError, load_registry, published_registry, registry_path, validate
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


# PI decision, 24 December 2026. Keep these expectations independent of both loaders.
# SALSA ID, canonical FITS label, archive directory, low / nominal / high in Hz.
SETTINGS = [
    ("ch3oh_6668", M, "m_band", 6652518000, 6668518000, 6684518000),
    ("ch3oh_12178", X, "x_band", 12162595000, 12178595000, 12194595000),
    ("h2o_22235", "H2O 22235", "k_band", 22219080000, 22235080000, 22251080000),
    ("hi_1420", "HI 1420", "hi_1420", 1419405751, 1420405751, 1421405751),
    ("oh_1612", "OH 1612", "oh_1612", 1611231010, 1612231010, 1613231010),
    ("oh_1665", "OH 1665", "oh_1665", 1664901840, 1665401840, 1665901840),
    ("oh_1667", "OH 1667", "oh_1667", 1666859030, 1667359030, 1667859030),
    ("oh_1720", "OH 1720", "oh_1720", 1719529980, 1720529980, 1721529980),
    ("exoh_4765", "exOH 4765", "exoh_4765", 4764562000, 4765562000, 4766562000),
    ("exoh_6017", "exOH 6017", "exoh_6017", 6015746000, 6016746000, 6017746000),
    ("exoh_6031", "exOH 6031", "exoh_6031", 6029747000, 6030747000, 6031747000),
    ("exoh_6035", "exOH 6035", "exoh_6035", 6034092000, 6035092000, 6036092000),
    ("exoh_6049", "exOH 6049", "exoh_6049", 6048084000, 6049084000, 6050084000),
    ("h213co_4592", "H213CO 4592.976", "h213co_4592", 4592926000, 4592976000, 4593026000),
    ("h213co_4593", "H213CO 4593.098", "h213co_4593", 4593048000, 4593098000, 4593148000),
    ("h2co_4829", "H2CO 4829.664", "h2co_4829", 4828664000, 4829664000, 4830664000),
]


@pytest.fixture
def shipped(monkeypatch):
    monkeypatch.delenv("RT4_ARCHIVE_TRANSITIONS_FILE", raising=False)
    return load_registry()


def test_shipped_registry_matches_salsa(shipped):
    salsa = load_transition_registry()
    assert (salsa.schema_version, salsa.registry_version) == (2, "2.1")
    assert salsa.digest == "eb127f62f96b107c7f893849eb4afdb36d830db7f6c10316f961b57824436f37"
    assert len(shipped.lines) == len(salsa.transitions) == len(SETTINGS) == 16
    assert {t.id for t in salsa.transitions} == {row[0] for row in SETTINGS}
    assert set(shipped.lines) == {row[1] for row in SETTINGS}
    for identifier, label, band, low, nominal, high in SETTINGS:
        line = salsa[identifier]
        assert (line.fits_label, line.identification_frequency_hz) == (label, nominal)
        assert line.identification_range_hz == (low, high)
        assert salsa.identify(nominal).transition == line
        assert shipped.document()[label] == dict(sub_cat=band, frequency_range=[low, high])
        result = shipped.resolve({"FREQ": nominal}, band)
        assert result.transition == label and not result.issues
    assert not list(shipped.overlaps())
    for a, b in combinations(shipped.lines.values(), 2):
        assert a.frequency_range[1] < b.frequency_range[0] or b.frequency_range[1] < a.frequency_range[0]


@pytest.mark.parametrize("left,right,endpoints", [
    ("OH 1665", "OH 1667", [1665901840, 1665901841, 1666380435, 1666859029, 1666859030]),
    ("H213CO 4592.976", "H213CO 4593.098", [4593026000, 4593026001, 4593037000, 4593047999, 4593048000]),
])
def test_closed_gaps_and_order_independent_collision(shipped, left, right, endpoints):
    assert [shipped.resolve({"FREQ": hz}).transition for hz in endpoints] == [left, None, None, None, right]
    rules = shipped.document()
    rules[left]["frequency_range"][1] = endpoints[-1]
    for document in (rules, dict(reversed(rules.items()))):
        registry = validate(document)
        warning, = registry.overlaps()
        assert f"overlap at {endpoints[-1]} Hz" in warning
        result = registry.resolve(dict(FREQ=endpoints[-1], MOLECULE=right), rules[right]["sub_cat"])
        assert result.transition is None and "Ambiguous" in result.issues[0]


@pytest.mark.parametrize("identifier,label,band,low,nominal,high", SETTINGS)
def test_shipped_ranges(tmp_path, shipped, identifier, label, band, low, nominal, high):
    root = tmp_path / "input"
    folder = root / "109.871+2.114" / band
    folder.mkdir(parents=True)
    index = tmp_path / "index.zip"
    valid = [low, low + 0.25, nominal, nominal + 35, nominal + 70, high - 0.25, high]
    outside = [low - 1, low - 0.25, high + 0.25, high + 1]
    if label == M:
        valid.append(6668519000)
    for hz in valid + outside:
        amended(folder, f"{hz}.fits", MOLECULE=label, FREQ=hz, RESTFRQ=hz, FREQ1=hz, FREQ2=hz)
    other = "OH 1665" if label != "OH 1665" else "OH 1667"
    for name, text in (("case", label.lower()), ("different", other)):
        amended(folder, name + ".fits", MOLECULE=text, FREQ=nominal, RESTFRQ=nominal)
    bad = {
        "conflict": (dict(RESTFREQ=nominal + 1000), "RESTFREQ"),
        "one": (dict(FREQ1=nominal), "Incomplete"),
        "two": (dict(FREQ2=nominal), "Incomplete"),
        "grid": ({"HIERARCH GRIDMATCH": False}, "grid conflict"),
    }
    for name, (change, _) in bad.items():
        amended(folder, name + ".fits", **(dict(MOLECULE=label, FREQ=nominal, RESTFRQ=nominal) | change))
    for key in ("FREQ", "MOLECULE"):
        with fits.open(SAMPLES[0]) as hdus:
            hdus[1].header.update(MOLECULE=label, FREQ=nominal, RESTFRQ=nominal)
            del hdus[1].header[key]
            hdus.writeto(folder / f"missing-{key}.fits")
    wrong = folder.with_name("wrong")
    wrong.mkdir()
    amended(wrong, identifier + ".fits", MOLECULE=label, FREQ=nominal, RESTFRQ=nominal)
    assert refresh(root, index)["candidate_files"] == len(valid) + 2
    entry = document(index, "datasets/" + dataset_id("cepa", label))
    assert {r["rest_frequency_hz"] for r in entry["observations"]} == set(valid)
    assert archive.archive_summary(entry, {}).molecule == label.split()[0]
    assert {r["header"]["MOLECULE"] for r in entry["observations"] if r.get("warnings")} == {
        label.lower(), other}
    review = {Path(r["path"]).stem: str(r["reasons"]) for r in document(index, "review")["files"]}
    assert f"Expected {band}" in review[identifier]
    for key in ("FREQ", "MOLECULE"):
        assert key in review[f"missing-{key}"]
    for hz in outside:
        assert "outside configured range" in review[str(hz)]
    for name, (_, reason) in bad.items():
        assert reason in review[name]


def test_shipped_upgrade_preserves_pins_and_reclassifies_cache(shipped, tmp_path, monkeypatch):
    root, index = tmp_path / "live", tmp_path / "index.zip"
    source = root / "109.871+2.114"
    for _, label, band, _, nominal, _ in SETTINGS:
        (source / band).mkdir(parents=True)
        amended(source / band, "a.fits", MOLECULE=label, FREQ=nominal, RESTFRQ=nominal)
    legacy = {key: shipped.document()[key] for key in (M, X, "H2O 22235")}
    override = tmp_path / "old.yaml"
    override.write_text(yaml.safe_dump(legacy))
    monkeypatch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(override))
    assert refresh(root, index)["review_files"] == 13
    before = document(index)
    assert before["transition_digest"] == "cae7c3ac6780587c247f0f89888f565ba5908da325d31f7065241c7365d89c1d"
    with ZipFile(index) as old:
        evidence = old.read("cache.json")

    output = tmp_path / "snapshot"
    archive_pilot.run(root, output)
    manifest = output / "manifest.json"
    entries = json.loads(manifest.read_bytes())["datasets"]
    assert {e["dataset_id"] for e in entries} == set(before["datasets"])
    approvals = tmp_path / "approvals.json"
    approvals.write_text(json.dumps(dict(schema="rt4-archive-approvals-v1", approvals=[
        dict(dataset_id=e["dataset_id"], entry_sha256=archive.entry_sha256(e)) for e in entries])))
    pinned = manifest.read_bytes(), approvals.read_bytes()

    monkeypatch.delenv("RT4_ARCHIVE_TRANSITIONS_FILE")
    stats = refresh(root, index)
    assert stats["published"] and stats["reused"] == 16 and stats["scanned"] == stats["review_files"] == 0
    assert document(index)["transition_digest"] == shipped.digest
    assert set(document(index)["datasets"]) == {dataset_id("cepa", row[1]) for row in SETTINGS}
    with ZipFile(index) as current:
        assert current.read("cache.json") == evidence
    assert not refresh(root, index)["published"]
    assert pinned == (manifest.read_bytes(), approvals.read_bytes())
    client = create_app(config=dict(TESTING=True, ARCHIVE_ROOT=root, ARCHIVE_MANIFEST=manifest,
                                    ARCHIVE_APPROVALS=approvals)).test_client()
    client.get("/")
    assert open_request(client, dataset_id("cepa", "OH 1665")).status_code == 404
    assert open_request(client, KEY).status_code == 200
