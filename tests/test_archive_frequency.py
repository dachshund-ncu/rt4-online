"""Rest-frequency identity is independent of historical text and joint science."""

import json
from pathlib import Path
from zipfile import ZipFile

from astropy.io import fits
import numpy as np
import pytest

from rt4_online import archive_import, archive_live, archive_write
from rt4_online.api.services import matrix_data, native_map_data, spectrum_data
from rt4_online.archive import ArchiveConfigError
from rt4_online.archive_live import refresh
from rt4_online.archive_pilot import dataset_id
from rt4_online.datasets import ViewerError, load_dataset
from rt4_online.transitions import (IDENTIFICATION_POLICY, METHOD, MOLECULE_MISMATCH,
                                    RegistryError, load_registry)
from test_archive import open_request
from test_archive_handoff import pair, review, transfer
from test_archive_import import Client, groups
from test_archive_live import KEY, document, tree
from test_archive_replacement import app
from test_archive_write import Session, operator
from test_transitions import M, X, X_CARDS, X_KEY, policy
from test_viewer import SAMPLES, amended


HISTORICAL = 12178594730


def test_overlapping_rules_are_ambiguous_even_at_shared_endpoint(tree, policy, caplog):
    root, index, band = tree
    data, apply = policy
    # The first endpoint is discrete, legacy, and present in the other band's range.
    hz = data[M]["frequency_range"][1]
    data["Another line"] = dict(sub_cat="x_band", frequency_range=[hz, hz + 100])
    apply()
    amended(band, "polar.fits", FREQ1=hz, FREQ2=hz)
    assert refresh(root, index)["candidate_files"] == 0
    assert "overlap at 6668518070 Hz" in caplog.text
    for row in document(index, "review")["files"]:
        reason, = row["reasons"]
        assert "Ambiguous" in reason and "Another line" in reason and M in reason
    data["Another line"]["accepted_frequencies"] = [hz + 1]
    apply()
    assert not list(load_registry().overlaps())
    assert refresh(root, index)["candidate_files"] == 2
    rejection, = document(index, "review")["files"]
    assert "legacy" in rejection["reasons"][0]


def test_same_text_different_lines_shared_directory_and_flags(policy, tree):
    root, index, band = tree
    data, apply = policy
    data[X]["sub_cat"] = "m_band"
    apply()
    for name in ("first.fits", "second.fits"):
        amended(band, name, **(X_CARDS | dict(MOLECULE=M, RDECL1=6668518070, RDECL2=6668518070)))
    sidecar = band / "flagged_obs.dat"
    sidecar.write_text("a.fits\nfirst.fits\n")
    assert refresh(root, index)["datasets"] == 2
    assert set(document(index)["datasets"]) == {KEY, X_KEY}
    original, other = (Session(operator(tree), key) for key in (KEY, X_KEY))
    assert original.dataset.archive_transition == M and other.dataset.archive_transition == X
    assert original.flags()["count"] == other.flags()["count"] == 1
    other.edit()
    assert other.apply().status_code == 200 and sidecar.read_text() == "a.fits\n"


def test_archive_viewer_uses_verified_identity_and_keeps_literal_labels(tree):
    root, index, band = tree
    folder = band.with_name("x_band")
    folder.mkdir()
    labels = [X, M, "UNKNOWN", "Unlisted 0123", X.lower()]
    files = [amended(folder, f"{i}.fits", MOLECULE=label, FREQ=HISTORICAL, RESTFRQ=HISTORICAL,
                     RESTFREQ=HISTORICAL) for i, label in enumerate(labels)]
    assert refresh(root, index)["datasets"] == 2
    session = Session(operator(tree), X_KEY)
    loaded = session.dataset
    assert loaded.archive_transition == X
    assert len(loaded.observation_ids) == len(files)
    for identifier, original in zip(loaded.observation_ids, labels, strict=True):
        row = spectrum_data(loaded, identifier)
        properties = row["metadata"]
        assert properties["Original MOLECULE"] == properties["Molecule"] == original
        assert properties["Identified transition"] == X
        assert properties["Rest frequency"] == f"{HISTORICAL} Hz"
        assert properties["Identification"] == METHOD
        assert properties.get("Diagnostic") == (MOLECULE_MISMATCH if original != X else None)
        assert properties["Archive registry SHA-256"] == load_registry().digest
        assert row["observation"]["rest_frequency_hz"] == HISTORICAL
    assert not any("MOLECULE" in warning for warning in native_map_data(loaded, "I")["warnings"])
    samples = matrix_data(loaded, "I")["amplitude"]
    np.testing.assert_array_equal(samples, np.column_stack([s.i_tab for s in loaded._spectra]))
    local = load_dataset(files)
    assert local.archive_transition is None
    with pytest.raises(ViewerError, match="same spectral transition"):
        matrix_data(local, "I")

    # Admission is unchanged at the modern setting, but a 270 Hz difference is real.
    amended(folder, "modern.fits", **X_CARDS, FREQ1=X_CARDS["FREQ"], FREQ2=X_CARDS["FREQ"])
    assert refresh(root, index)["candidate_files"] == len(files) + 3
    mixed = Session(operator(tree), X_KEY).dataset
    for operation, error in ((native_map_data, "transition_mismatch"), (matrix_data, "incompatible_grid")):
        with pytest.raises(ViewerError) as failure:
            operation(mixed, "I")
        assert failure.value.code == error


def test_no_fallback_or_choice_between_cards(tree):
    root, index, band = tree
    for key in ("FREQ", "MOLECULE"):
        with fits.open(SAMPLES[0]) as hdus:
            del hdus[1].header[key]
            hdus.writeto(band / f"missing-{key}.fits")
    amended(band, "text.fits", FREQ="6668518070")
    amended(band, "number.fits", MOLECULE=123)
    amended(band, "hands.fits", FREQ1=6668518070, FREQ2=HISTORICAL)
    amended(band, "rest.fits", RESTFRQ=HISTORICAL, RESTFREQ=6668518070)
    amended(band, "directory.fits", **(X_CARDS | dict(MOLECULE=M)))
    with fits.open(SAMPLES[0]) as hdus:
        hdus[0].header["RESTFREQ"] = HISTORICAL
        hdus.writeto(band / "primary.fits")
    with fits.open(SAMPLES[0]) as hdus:
        hdus[1].header.append(("FREQ", 6668518070))
        hdus.writeto(band / "duplicate.fits")
    stats = refresh(root, index)
    assert stats["candidate_files"] == 2 and stats["review_files"] == 9
    errors = {Path(r["path"]).stem: str(r["reasons"]) for r in document(index, "review")["files"]}
    assert "Expected x_band" in errors["directory"] and "HDU 0 RESTFREQ" in errors["primary"]
    assert "Repeated HDU 1 FREQ" in errors["duplicate"]


def test_a33_cache_upgrades_once_with_same_registry(tree, monkeypatch):
    root, index, band = tree
    opened = Session(operator(tree))
    initial = opened.client.get(opened.url).json
    info = document(index)
    amended(band, "old.fits", MOLECULE="UNKNOWN")
    cold = index.with_name("cold.zip")
    refresh(root, cold)
    cache = document(cold, "cache")
    assert all("identified_transition" not in item["row"] for item in cache.values())
    info["schema"] = "rt4-live-index-v1"
    del info["identification_policy"]
    assert info["transition_digest"] == load_registry().digest
    with ZipFile(index, "w") as archive:
        archive.writestr("index.json", json.dumps(info))
        archive.writestr("cache.json", json.dumps(cache))
    with pytest.raises(ArchiveConfigError, match="refresh"):
        operator(tree)
    monkeypatch.setattr(archive_live, "read_observation", lambda *a, **k: pytest.fail("Decoded cached spectrum"))
    migrated = refresh(root, index)
    assert migrated["published"] and migrated["reused"] == 3 and migrated["scanned"] == 0
    for name in ("cache", "review", "datasets/" + KEY):
        assert document(index, name) == document(cold, name)
    assert document(index)["identification_policy"] == IDENTIFICATION_POLICY
    assert opened.client.get(opened.url).json == initial
    unchanged = index.read_bytes()
    assert not refresh(root, index)["published"] and index.read_bytes() == unchanged


def test_replacement_across_literal_labels_and_stale_review(app, tree, tmp_path, policy):
    root, index, band = tree
    data, apply = policy
    refresh(root, index)
    user = Client(app)
    path = amended(tmp_path, "other.fits", MOLECULE="UNKNOWN")
    key = user.add(path)
    row, = user.review()
    assert row["status"] == "Replacement available" and row["flagged"]
    assert row["identified_transition"] == M and MOLECULE_MISMATCH in row["warnings"]
    del data[X]
    apply()
    refresh(root, index)
    assert user.confirm(key, confirm="replace").status_code == 409
    assert (band / "a.fits").read_bytes() == SAMPLES[0].read_bytes()
    user.review()
    assert user.confirm(key, confirm="replace").status_code == 200
    manifest, = tmp_path.glob("index.zip.versions/*/manifest.json")
    record = json.loads(manifest.read_bytes())
    assert record["identification_policy"] == IDENTIFICATION_POLICY
    item, = record["observations"]
    assert item["identified_transition"] == M
    assert item["previous"]["header"]["MOLECULE"] == M and item["new"]["header"]["MOLECULE"] == "UNKNOWN"
    assert (band / "a.fits").read_bytes() == path.read_bytes()
    assert (band / "flagged_obs.dat").read_text() == "a.fits\n"
    duplicate = Client(app)
    duplicate.add(path, "again.fits")
    assert duplicate.review()[0]["status"] == "Duplicate"


def test_ssddr_snapshot_identified_in_archive_review(pair, tree):
    with fits.open(pair.entry.result, mode="update") as hdus:
        hdus[1].header["MOLECULE"] = "UNKNOWN"
    pair.entry.download_deadline = 0
    pair.entry.download_token(900)
    result = transfer(pair)
    assert result.status_code == 200
    user = review(pair, result.json["batch"])
    row, = user.review()
    assert row["header"]["MOLECULE"] == "UNKNOWN" and row["identified_transition"] == M
    assert MOLECULE_MISMATCH in row["warnings"] and row["status"] == "Ready"
    assert user.confirm(row["id"]).status_code == 200
    assert (tree[2] / row["path"]).read_bytes() == pair.entry.result.read_bytes()


@pytest.mark.parametrize("operation", ["flags", "import", "replace"])
def test_pending_policy_mismatch_cannot_cross_refresh(tree, app, operation, monkeypatch):
    root, index, band = tree
    original = index.read_bytes()
    journal = archive_write.journal_path(index) if operation == "flags" else archive_import.pending_path(index)
    module = archive_write if operation == "flags" else archive_import
    if operation == "replace":
        from rt4_online import archive_replacement
        module = archive_replacement
    write = module.atomic_bytes

    class Interrupted(BaseException):
        pass

    def stop_after_journal(fd, name, raw, *args):
        write(fd, name, raw, *args)
        if name == journal.name:
            raise Interrupted

    if operation == "flags":
        session = Session(operator(tree))
        session.edit()
    else:
        user = Client(app)
        incoming = amended(index.parent, MOLECULE="UNKNOWN") if operation == "replace" else SAMPLES[2]
        key = user.add(incoming)
        user.review()
    with monkeypatch.context() as patch:
        patch.setattr(module, "atomic_bytes", stop_after_journal)
        with pytest.raises(Interrupted):
            if operation == "flags":
                session.apply()
            else:
                user.confirm(key, confirm=operation)
    saved = json.loads(journal.read_bytes())
    assert saved.pop("identification_policy") == IDENTIFICATION_POLICY
    journal.write_text(json.dumps(saved))
    with pytest.raises(RegistryError, match="identification policy"):
        refresh(root, index)
    assert journal.exists() and index.read_bytes() == original
    assert (band / "flagged_obs.dat").read_text() == "a.fits\n"
    assert (band / "a.fits").read_bytes() == SAMPLES[0].read_bytes()


def test_ambiguous_import_cannot_use_label_as_tiebreaker(app, tree, tmp_path, policy):
    root, index, band = tree
    data, apply = policy
    hz = 1665901840
    data["OH 1665"] = dict(sub_cat="oh_1665", frequency_range=[1664901840, hz])
    data["OH 1667"] = dict(sub_cat="oh_1667", frequency_range=[hz, 1667859030])
    apply()
    refresh(root, index)
    user = Client(app)
    item = user.add(amended(tmp_path, MOLECULE="OH 1665", FREQ=hz, RESTFRQ=hz))
    rows, proposals = groups(user)
    row, = rows
    assert row["identified_transition"] is None and "Ambiguous" in str(row["blockers"])
    assert not proposals and user.confirm(item).status_code == 422
    assert set(band.parent.iterdir()) == {band}


def test_unresolved_rest_cannot_enter_x_band(app, tree, tmp_path):
    root, index, band = tree
    incoming = amended(tmp_path, "unresolved.fits", MOLECULE=X, FREQ=2178595000, RESTFRQ=2178595000)
    user = Client(app)
    key = user.add(incoming)
    row, = user.review()
    assert row["identified_transition"] is None and row["status"] == "Requires review"
    assert "outside configured ranges" in str(row["blockers"])
    assert user.confirm(key).status_code == 422
    wrong = band.with_name("x_band")
    assert not wrong.exists()
    wrong.mkdir()
    incoming.rename(wrong / incoming.name)
    assert refresh(root, index)["candidate_files"] == 2
    rejected, = document(index, "review")["files"]
    assert rejected["identified_transition"] is None and "outside configured ranges" in str(rejected["reasons"])


def test_same_epoch_separate_transitions_and_flag_scopes(app, tree, tmp_path):
    root, index, band = tree
    user = Client(app)
    incoming = {}
    for label, hz in [("OH 1665", 1665401840), ("OH 1667", 1667359030),
                      ("H213CO 4592.976", 4592976000), ("H213CO 4593.098", 4593098000)]:
        path = amended(tmp_path, f"{hz}.fits", OBJECT="new", MOLECULE="UNKNOWN", FREQ=hz, RESTFRQ=hz)
        incoming[dataset_id("new", label)] = (user.add(path, "a.fits"), path, label)
    _, proposals = groups(user)
    assert proposals.keys() == incoming.keys()
    names = {key: "107.29+5.64" for key in proposals}
    rows, proposals = groups(user, names)
    assert all(r["status"] == "New source" and MOLECULE_MISMATCH in r["warnings"] for r in rows)
    ids = [row["id"] for row in rows]
    sidecar = tmp_path / "flagged_obs.dat"
    sidecar.write_bytes(b"A.fits\na.fits\n")
    flag = user.add(sidecar)
    rows, _ = groups(user, names)
    flagged = dataset_id("new", "OH 1665")
    assert user.confirm(*ids, sources=names, flags={flag: flagged}).status_code == 200
    assert set(document(index)["datasets"]) == {KEY, *incoming}
    assert {p.name for p in (root / "107.29+5.64").iterdir()} == {
        "oh_1665", "oh_1667", "h213co_4592", "h213co_4593"}
    for row in rows:
        key = row["group"]
        identifier, original, label = incoming[key]
        assert row["id"] == identifier and row["identified_transition"] == label
        path = root / names[key] / proposals[key]["band"] / "a.fits"
        assert path == root / row["destination"] and path.read_bytes() == original.read_bytes()
        assert document(index)["datasets"][key]["excluded_count"] == int(key == flagged)
        if key != flagged:
            session = Session(app, key)
            assert session.dataset.archive_transition == label and len(session.ids) == 1
    assert (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"
    pair = [dataset_id("new", line) for line in ("H213CO 4592.976", "H213CO 4593.098")]
    assert open_request(user.client, pair).status_code == 404


def test_new_exoh_band_and_repeated_replacement(app, tree, tmp_path):
    root, index, band = tree
    original = {p: p.read_bytes() for p in band.iterdir()}
    label = "exOH 6031"
    key = dataset_id("cepa", label)
    target = band.parent / "exoh_6031/a.fits"
    for version in range(3):
        user = Client(app)
        path = amended(tmp_path, f"v{version}.fits", MOLECULE=M, FREQ=6030747000, RESTFRQ=6030747000,
                       CALIB=version + 1)
        item = user.add(path, "a.fits")
        row, = user.review()
        assert row["identified_transition"] == label and root / row["destination"] == target
        if version == 0:
            assert row["status"] == "New band"
            assert user.confirm(item, confirm="replace").status_code == 422
            assert not target.exists()
            assert user.confirm(item, sources={key: band.parent.name}).status_code == 200
        else:
            assert row["status"] == "Replacement available" and not row["flagged"]
            assert user.confirm(item, confirm="replace").status_code == 200
        assert target.read_bytes() == path.read_bytes()
        assert set(document(index)["datasets"]) == {KEY, key}
        assert {p: p.read_bytes() for p in band.iterdir()} == original
    assert len(list(tmp_path.glob("index.zip.versions/*/manifest.json"))) == 2
    assert set(band.parent.iterdir()) == {band, target.parent}
