"""Contract tests on disposable ZIP generations and pinned manifests."""

import os
from zipfile import ZipFile

import pytest

from rt4_online import archive, archive_live, archive_write, create_app
from rt4_online.archive_index import MappingSnapshot
from rt4_online.archive_live import refresh
from rt4_online.archive_matching import Catalogue
from test_archive import open_request
from test_archive_collections import OTHER, variant
from test_archive_flags import snapshot
from test_archive_live import KEY, config, tree
from test_archive_write import Session, operator, pilot_app
from test_transitions import X, X_CARDS, X_KEY, policy


def test_pinned_approval(tmp_path):
    options, key, _ = snapshot(tmp_path, b"a.fits\na.fits\nghost.fits\n")
    index = create_app(config=options).extensions["archive_index"]
    view = index.read()
    assert index.read() is view and not view.generation.stamp
    assert view.generation.generated_utc is None
    assert view.catalogue().choices[key].count == 3
    assert view.select([key]).excluded_count is None
    for ids in ([], [key, key], ["unapproved"], [key, "unapproved"]):
        assert view.select(ids) is None


def test_selective_operations_do_not_browse_or_decode_again(tree, monkeypatch):
    root, index, band = tree
    variant(band / "run/b.fits", "CepA", 1)
    refresh(root, index)
    app = create_app(config=config(root, index, [OTHER, KEY]))
    reader = app.extensions["archive_index"]
    view = reader.read()
    page = view.catalogue()
    assert list(page.choices) == [OTHER, KEY] and list(page.filters) == [OTHER, KEY]
    with pytest.raises(TypeError):
        page.choices[KEY] = None
    client = app.test_client()
    client.get("/archive")
    with client.session_transaction() as state:
        form = dict(csrf=state["csrf"], dataset_id=[KEY, OTHER])

    def unexpected(*args):
        pytest.fail("Redundant catalogue, scan or ZIP read")

    monkeypatch.setattr(ZipFile, "read", unexpected)
    monkeypatch.setattr(archive_live, "scan", unexpected)
    monkeypatch.setattr(MappingSnapshot, "catalogue", unexpected)
    assert reader.read().generation == view.generation
    assert reader.read().select([KEY]) is page.choices[KEY]
    with monkeypatch.context() as patch:
        patch.setattr(archive.ArchiveFile, "_open", unexpected)
        assert client.post("/archive/flag-counts", data=form).json["counts"] == {KEY: 1, OTHER: 0}
        listing = client.post("/archive/download/list", data=form).json
        assert [r["filename"] for r in listing["observations"]] == ["a.fits", "b.fits", "b.fits"]
    assert open_request(client, [KEY, OTHER]).status_code == 200


def test_shared_flags_and_private_evidence(tree, policy):
    root, index, band = tree
    rules, save = policy
    rules[X]["sub_cat"] = "m_band"
    save()
    variant(band / "x.fits", "cepa", **X_CARDS)
    variant(band / "x2.fits", "cepa", 1, **X_CARDS)
    (band / "bad.fits").write_bytes(b"bad")
    (band / "flagged_obs.dat").write_text("a.fits\nx.fits\nx.fits\nold.fits\n")
    refresh(root, index)
    view = pilot_app(tree).extensions["archive_index"].read()
    assert view.select([KEY, X_KEY]) is None
    assert [view.select([key]).excluded_count for key in (KEY, X_KEY)] == [1, 1]
    app = create_app(config=config(root, index))
    live = app.extensions["archive"]
    restricted = app.extensions["archive_index"].read()
    assert list(restricted.catalogue().choices) == [KEY] and restricted.select([X_KEY]) is None
    catalogue = Catalogue(live, app.extensions["resources"], replacements=True)
    inventory = catalogue.inventory()
    assert catalogue.inventory() is inventory
    assert ("cepa", X) in inventory.withheld
    for name in ("bad.fits", "x.fits"):
        assert inventory.matches["destination", str((band / name).relative_to(root))] == "another indexed file"
    assert len(inventory.targets) == 2


@pytest.mark.parametrize("raw", [None, b"bad\x00", b"\xff"])
def test_changed_sidecar_does_not_mutate_snapshot(tree, raw):
    root, index, band = tree
    app = create_app(config=config(root, index))
    live = app.extensions["archive"]
    before = live.read()
    version = live.version
    flags = band / "flagged_obs.dat"
    if raw is None:
        flags.unlink()
    else:
        flags.write_bytes(raw)
    refresh(root, index)
    with live.evidence(version, app.extensions["resources"]) as stale:
        assert stale is None
    after = live.read()
    assert after.generation != before.generation
    assert before.select([KEY]).excluded_count == 1
    if raw is None:
        assert after.select([KEY]).flag_file is None
    else:
        assert after.select([KEY]) is None


def test_damaged_zip_is_not_served_from_cache(tree):
    root, index, band = tree
    live = archive_live.LiveArchive(root, index, [KEY])
    before = live.read()
    temporary = index.with_suffix(".bad")
    temporary.write_bytes(index.read_bytes()[:-32])
    os.replace(temporary, index)
    with pytest.raises(archive.ArchiveConfigError):
        live.read()
    assert before.select([KEY]).count == 2


def test_read_recovers_pending_publication_even_with_cached_version(tree, monkeypatch):
    root, index, band = tree
    app = operator(tree)
    reader = app.extensions["archive_index"]
    before = reader.read()
    user = Session(app)
    user.edit(1)
    rename = os.replace

    def interrupt(src, dst, **kwargs):
        if dst == index:
            raise KeyboardInterrupt
        return rename(src, dst, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            user.apply()
    journal = archive_write.journal_path(index)
    assert journal.exists()
    assert reader.read().select([KEY]) == before.select([KEY])
    assert not journal.exists() and (band / "flagged_obs.dat").read_bytes() == b"a.fits\n"


def test_reused_dataset_still_requires_valid_crc(tree):
    root, index, band = tree
    live = archive_live.LiveArchive(root, index, [KEY])
    before = live.read()
    # Corrupt only the central directory CRC, retaining identical decompressed JSON.
    data = bytearray(index.read_bytes())
    entry = data.rindex(f"datasets/{KEY}.json".encode())
    header = data.rindex(b"PK\x01\x02", 0, entry)
    data[header + 16] ^= 1
    damaged = index.with_suffix(".bad")
    damaged.write_bytes(data)
    os.replace(damaged, index)
    with pytest.raises(archive.ArchiveConfigError, match="Cannot read live index"):
        live.read()
    assert live.current[0][KEY] is before.select([KEY])
