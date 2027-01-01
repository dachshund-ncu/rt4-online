"""S6. Exercise real application services on disposable FITS and private state only."""

from contextlib import nullcontext
import errno
from hashlib import sha256
import json
import os
import pty
import select
import subprocess
import sys
from time import monotonic

from astropy.io import fits
import pytest

from rt4_online import archive_history as history, archive_live, archive_replacement, pilot
from rt4_online.archive_pilot import dataset_id
from test_archive_import import Client
from test_archive_live import document, tree
from test_archive_replacement import app, change
from test_molecule import execute, local, report
from test_pilot import launcher, settings_files
from test_viewer import SAMPLES, amended


def samples(band, *, checksum=True):
    originals = {}
    for i, name in enumerate(("sample.fits", "second.fits")):
        path = band / name
        with fits.open(SAMPLES[i]) as hdus:
            for hdu in hdus:
                hdu.header["MOLECULE"] = "ch3oh 6668"
            hdus.writeto(path, checksum=checksum)
        originals[path] = path.read_bytes()
    (band / "flagged_obs.dat").write_bytes(b"# Preserve\r\nsample.fits\r\n")
    return originals


def snapshot(*roots):
    return {p: (p.lstat().st_ctime_ns, p.read_bytes() if p.is_file() and not p.is_symlink() else None)
            for root in roots for p in root.rglob("*")}


def session(script, arguments, steps):
    """Provide input only once the real terminal has displayed the corresponding prompt."""
    master, slave = pty.openpty()
    data = b""
    deadline = monotonic() + 40
    try:
        with subprocess.Popen([script, *arguments], stdin=slave, stdout=slave, stderr=slave) as child:
            os.close(slave)
            offset = 0
            try:
                while True:
                    assert select.select([master], [], [], max(0, deadline - monotonic()))[0], data
                    try:
                        block = os.read(master, 16384)
                    except OSError as exc:
                        if exc.errno != errno.EIO:
                            raise
                        break
                    if not block:
                        break
                    data += block
                    if steps and steps[0][0] in data[offset:]:
                        offset = len(data)
                        os.write(master, steps.pop(0)[1])
            finally:
                if child.poll() is None and (steps or monotonic() >= deadline):
                    child.kill()
        assert child.returncode == 0 and not steps, data
        return data.decode()
    finally:
        os.close(master)


def test_fresh_terminal_round_trip(launcher, settings_files, tmp_path):
    script = tmp_path / "start"
    root, state = tmp_path / "fits", tmp_path / "state"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    settings_files[0].write_text(f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\n"
                                 "RT4_ARCHIVE_ALLOW_UPLOADS=1\nRT4_ARCHIVE_ALLOW_REPLACEMENTS=1\n")
    assert json.loads(launcher("history", "--json")) == {"transactions": []}
    assert not state.exists()
    originals = samples(band)
    flag = band / "flagged_obs.dat"
    flags = snapshot(band)[flag]
    launcher("refresh")
    launcher("normalize-molecule")
    for path in originals:
        oid = sha256(path.relative_to(root).as_posix().encode()).hexdigest()
        session(script, ["normalize-molecule", "--observation", oid, "--apply"], [(b"[y/N]", b"y\n")])
        assert path.read_bytes() != originals[path]
    before = snapshot(root, state)
    newest, desired = json.loads(launcher("history", "--list", "--json"))["transactions"]
    assert newest["utc"] > desired["utc"]
    assert desired["destinations"] == ["109.871+2.114/m_band/sample.fits"]
    arguments = ["history", "--since", desired["utc"], "--until", newest["utc"],
                 "--product", "SAMPLE.fits", "--source", "CepA"]
    assert json.loads(launcher(*arguments, "--json"))["transactions"] == [desired]
    detail = json.loads(launcher("history", "--show", desired["transaction"], "--json"))
    assert detail["eligible"] == 1 and detail["available"]
    assert str(tmp_path) not in json.dumps(detail)
    assert "Transaction number" not in launcher("history")
    assert "TTY" in launcher("normalize-molecule", "--restore", desired["transaction"], "--apply", ok=False)
    prompt, confirm = b"Transaction number", b"Restore 1 FITS?"
    cancelled = session(script, arguments, [(prompt, b"99\n"), (prompt, b"1\n"), (confirm, b"b\n"),
                                            (prompt, b"1\n"), (confirm, b"\n")])
    assert "Cancelled" in cancelled and "ch3oh 6668" in cancelled and "CH3OH 6668" in cancelled
    assert snapshot(root, state) == before
    result = session(script, arguments, [(prompt, b"1\n"), (confirm, b"yes\n")])
    assert "Committed MOLECULE transaction" in result and str(tmp_path) not in result + cancelled
    assert "second.fits" not in result
    first, second = originals
    assert first.read_bytes() == originals[first]
    after = snapshot(band)
    assert after[second] == before[second] and after[flag] == flags
    cache = document(state / "index.zip", "cache")
    for path in originals:
        row = cache[path.relative_to(root).as_posix()]
        assert row["row"]["sha256"] == sha256(path.read_bytes()).hexdigest()
        assert row["stat"] == archive_live.fingerprint(path.stat())
    assert not archive_live.refresh(root, state / "index.zip")["published"]
    assert json.loads(launcher(*arguments, "--json"))["transactions"][0]["restoration"] == "already restored"
    manifest, _ = report(state)
    launcher("normalize-molecule", "--restore", newest["transaction"], "--manifest", str(manifest), "--apply")
    assert second.read_bytes() == originals[second] and snapshot(band)[flag] == flags


@pytest.fixture
def batch(local, monkeypatch):
    state, band = local
    monkeypatch.setenv("HOME", str(state.parent))
    # CFITSIO timestamps checksum comments. Use deterministic bytes for the repeated-version test.
    originals = samples(band, checksum=False)
    pilot.run("molecule-report")
    execute(state)
    folder, = (state / "index.zip.versions").iterdir()
    return state, band, originals, folder


def simulate(monkeypatch, *answers, filters=()):
    for stream in (sys.stdin, sys.stdout):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    script = iter(answers)

    def reply(prompt):
        result = next(script)
        if isinstance(result, BaseException):
            raise result
        return result() if callable(result) else result

    monkeypatch.setattr("builtins.input", reply)
    monkeypatch.setattr(sys, "argv", ["rt4-online", "history", *filters])
    pilot.main()


@pytest.mark.parametrize("answer", ["", "no", "ok", "1", EOFError(), KeyboardInterrupt()])
def test_default_cancel(batch, monkeypatch, answer):
    state, band, _, _ = batch
    before = snapshot(state, band)
    simulate(monkeypatch, "abc", "-1", "0", "1", answer)
    assert snapshot(state, band) == before


def test_partial_restore_and_newer_identical_normalization(batch, monkeypatch):
    state, band, originals, folder = batch
    first, second = originals
    normalized = first.read_bytes()
    other = second.read_bytes()
    simulate(monkeypatch, "1", "y", filters=["--product", "sample.fits"])
    assert first.read_bytes() == originals[first] and second.read_bytes() == other
    execute(state)
    assert first.read_bytes() == normalized
    entries = history.discover(band.parents[1], state / "index.zip")
    latest, restored, old = entries
    assert restored.restore == old.transaction == folder.name
    assert latest.operation == history.NORMALIZE
    before = snapshot(state, band)
    review = history.preview(band.parents[1], state / "index.zip", pilot.configuration(quiet=True), old, old.records)
    assert not review.details["available"] and review.details["eligible"] == 1
    assert "already restored" in next(p for p in review.details["products"] if p["destination"].endswith("sample.fits"))["reasons"]
    with pytest.raises(ValueError):
        execute(state, restore=folder.name)
    assert snapshot(state, band) == before
    execute(state, restore=folder.name, observation=[sha256(b"109.871+2.114/m_band/second.fits").hexdigest()])
    assert second.read_bytes() == originals[second] and first.read_bytes() == normalized


@pytest.mark.parametrize("damage", ["backup", "missing", "destination", "delete", "manifest", "outcome",
                                    "receipt", "report", "index", "flags", "refresh", "busy", "pending"])
def test_changed_after_preview_refuses_write(batch, monkeypatch, damage):
    state, band, _, folder = batch
    before = {}
    backup = next(folder.glob("*.fits"))
    dest = band / "sample.fits"

    def change_after_review():
        if damage == "backup":
            backup.write_bytes(b"corrupt")
        elif damage == "missing":
            backup.unlink()
        elif damage == "destination":
            dest.write_bytes(SAMPLES[-1].read_bytes())
        elif damage == "delete":
            dest.unlink()
        elif damage == "manifest":
            with (folder / "manifest.json").open("ab") as out:
                out.write(b" ")
        elif damage == "outcome":
            (folder / "outcome.json").unlink()
        elif damage == "receipt":
            (state / "molecule-current.json").write_text("{}")
        elif damage == "report":
            report(state)[0].write_text("{}")
        elif damage == "index":
            (state / "index.zip").touch()
        elif damage == "flags":
            (band / "flagged_obs.dat").write_text("second.fits\n")
        elif damage == "refresh":
            pilot.run("refresh")
        elif damage == "pending":
            (state / "index.zip.import-pending").write_bytes(b"{}")
        before.update(snapshot(band, state))
        return "y"

    guard = archive_live.refresh_lock(state / "index.zip") if damage == "busy" else nullcontext()
    with guard, pytest.raises(SystemExit) as failure:
        simulate(monkeypatch, "1", change_after_review)
    assert failure.value.code == 1 and before and snapshot(band, state) == before


@pytest.mark.parametrize("damage", ["missing", "corrupt", "symlink", "incomplete", "rolled_back", "wrong_id",
                                    "invalid", "foreign", "unsafe", "labels", "audit", "access"])
def test_unavailable_preview(batch, monkeypatch, capsys, damage):
    state, band, _, folder = batch
    outcome = folder / "outcome.json"
    backup = next(folder.glob("*.fits"))
    manifest = folder / "manifest.json"
    if damage == "missing":
        backup.unlink()
    elif damage == "corrupt":
        backup.write_bytes(b"bad")
    elif damage == "symlink":
        backup.unlink()
        backup.symlink_to(band / "sample.fits")
    elif damage == "incomplete":
        outcome.unlink()
    elif damage in ("rolled_back", "wrong_id"):
        data = json.loads(outcome.read_bytes())
        data["outcome" if damage == "rolled_back" else "transaction"] = damage
        outcome.write_text(json.dumps(data))
    elif damage == "invalid":
        manifest.write_text("{")
    elif damage == "audit":
        (state / "molecule-current.json").unlink()
    elif damage == "access":
        monkeypatch.setenv("RT4_ARCHIVE_ALLOW_REPLACEMENTS", "0")
    else:
        data = json.loads(manifest.read_bytes())
        if damage == "labels":
            data["observations"][0]["previous"]["labels"][0][2] = "incorrect"
        elif damage == "foreign":
            data["root"] = "/foreign/private"
        else:
            data["observations"][0]["destination"] = "../secret/file.fits"
        manifest.write_text(json.dumps(data))
    before = snapshot(state, band)
    capsys.readouterr()
    simulate(monkeypatch, filters=["--show", folder.name, "--json"])
    text = capsys.readouterr().out
    assert str(state) not in text and "private" not in text and "secret" not in text
    assert not json.loads(text)["available"]
    assert snapshot(state, band) == before


def test_complete_replacement_inspection(tree, tmp_path, app):
    root, index, band = tree
    for number in (1, 2):
        user = Client(app)
        item = user.add(change(tmp_path, number=number))
        user.review()
        assert user.confirm(item, confirm="replace").status_code == 200
    before = snapshot(root, index.parent)
    newest, old = history.discover(root, index)
    assert old.operation == newest.operation == history.REPLACE
    for entry in (newest, old):
        result = history.preview(root, index, {}, entry, entry.records)
        row, = result.details["products"]
        assert not result.details["available"] and row["backup_verified"]
        assert row["current_sha256"] == sha256((band / "a.fits").read_bytes()).hexdigest()
        assert ("later transaction" in row["reasons"]) == (entry == old)
        assert row["flagged_at_commit"] and "Add observations" in result.details["guidance"][0]
    assert snapshot(root, index.parent) == before


def test_interrupted_restore_is_not_recovered_by_history(batch, monkeypatch, capsys):
    state, band, _, _ = batch
    root, index = band.parents[1], state / "index.zip"
    original = {p: p.read_bytes() for p in band.iterdir()}
    install = archive_replacement.install

    class Interruption(BaseException):
        pass

    def stop_after_swap(*args):
        install(*args)
        raise Interruption

    with monkeypatch.context() as patch:
        patch.setattr(archive_replacement, "install", stop_after_swap)
        with pytest.raises(Interruption):
            simulate(patch, "1", "yes")
    assert (state / "index.zip.import-pending").exists()
    assert sum(path.read_bytes() != content for path, content in original.items()) == 1
    before = snapshot(state, band)
    interrupted, prior = history.discover(root, index)
    assert interrupted.outcome == "incomplete" and interrupted.restore == prior.transaction
    capsys.readouterr()
    with pytest.raises(SystemExit) as failure:
        simulate(monkeypatch, filters=["--show", prior.transaction, "--json"])
    assert failure.value.code == 1 and "Pending" in json.loads(capsys.readouterr().out)["error"]
    assert snapshot(state, band) == before
    archive_live.refresh(root, index)
    assert history.discover(root, index)[0].outcome == "rolled_back"
    assert not (state / "index.zip.import-pending").exists()
    assert all(path.read_bytes() == content for path, content in original.items())


def test_changed_choice_before_preview(batch, monkeypatch):
    state, band, _, folder = batch
    before = {}

    def switch():
        data = json.loads((folder / "manifest.json").read_bytes())
        data["observations"].pop()
        (folder / "manifest.json").write_text(json.dumps(data))
        before.update(snapshot(band, state))
        return "1"

    with pytest.raises(SystemExit) as failure:
        simulate(monkeypatch, switch)
    assert failure.value.code == 1 and snapshot(band, state) == before


@pytest.mark.parametrize("args", [["--force"], ["--yes"], ["--apply"], ["--product", ""],
                                  ["--since", "invalid"], ["--since", "2020-01-02", "--until", "2020-01-01"]])
def test_invalid_arguments_cannot_authorize(local, args, monkeypatch):
    with pytest.raises(SystemExit) as failure:
        simulate(monkeypatch, filters=args)
    assert failure.value.code == 2 and not local[0].exists()


def test_machine_error_does_not_expose_configuration(local, monkeypatch, capsys):
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", "/unavailable/private/secret")
    with pytest.raises(SystemExit) as failure:
        simulate(monkeypatch, filters=["--json"])
    captured = capsys.readouterr()
    assert failure.value.code == 1 and "error" in json.loads(captured.out)
    assert not captured.err and "secret" not in captured.out


def test_multi_file_restore_and_broken_lineage(batch, monkeypatch):
    state, band, originals, folder = batch
    root, index = band.parents[1], state / "index.zip"
    simulate(monkeypatch, "1", "yes")
    assert all(p.read_bytes() == raw for p, raw in originals.items())
    restored, prior = history.discover(root, index)
    assert restored.restore == prior.transaction == folder.name
    assert prior.summary(prior.records)["restoration"] == "already restored"
    execute(state)
    evidence = state / "index.zip.versions" / restored.transaction / "manifest.json"
    changed = json.loads(evidence.read_bytes())
    changed["restore"] = "0" * 32
    evidence.write_text(json.dumps(changed))
    newest = history.discover(root, index)[0]
    assert set(newest.excluded.values()) == {"inconsistent version history"}
    before = snapshot(state, band)
    with pytest.raises(ValueError):
        execute(state, restore=newest.transaction)
    assert snapshot(state, band) == before


@pytest.mark.parametrize("value, display", [("N/A", "N/A"), ("/private/secret", "[redacted]")])
def test_free_text_label_is_not_a_path(local, monkeypatch, capsys, value, display):
    state, band = local
    monkeypatch.setenv("HOME", str(state.parent))
    path = amended(band, MOLECULE=value)
    original = path.read_bytes()
    pilot.run("molecule-report")
    execute(state)
    folder, = (state / "index.zip.versions").iterdir()
    capsys.readouterr()
    simulate(monkeypatch, filters=["--show", folder.name, "--json"])
    text = capsys.readouterr().out
    assert "secret" not in text
    assert json.loads(text)["products"][0]["previous_labels"] == [[1, display]]
    execute(state, restore=folder.name)
    assert path.read_bytes() == original


@pytest.mark.parametrize("source", ["CepA_HW2", "CepA/HW2", r"CepA\HW2", "Cep A (HW2) +1.5, v-2"])
def test_object_explicit_restore(local, monkeypatch, source):
    state, band = local
    monkeypatch.setenv("HOME", str(state.parent))
    target = amended(band, OBJECT=source, MOLECULE="ch3oh 6668")
    other = band / "other.fits"
    other.write_bytes(SAMPLES[1].read_bytes())
    flags = band / "flagged_obs.dat"
    flags.write_bytes(b"# Preserve\r\nchanged.fits\r\n")
    before = snapshot(band)
    pilot.run("molecule-report")
    execute(state, source=[source])
    folder, = (state / "index.zip.versions").iterdir()
    assert target.read_bytes() != before[target][1]
    execute(state, restore=folder.name, source=[source])
    after = snapshot(band)
    assert after[target][1] == before[target][1]
    assert after[other] == before[other] and after[flags] == before[flags]
    restored, prior = history.discover(band.parents[1], state / "index.zip")
    assert restored.restore == prior.transaction == folder.name
    for entry in (restored, prior):
        assert entry.outcome == "committed"
        row, = history.matches(entry, source=source)
        assert row["dataset"] == dataset_id(source, "CH3OH 6668")
        assert row["previous"]["header"]["OBJECT"] == row["new"]["header"]["OBJECT"] == source


@pytest.mark.parametrize("source, display", [
    ("CepA/HW2", "CepA/HW2"),
    ("Cep A / HW2", "Cep A / HW2"),
    ("/private/secret", "[redacted]"),
    ("file='/private/secret'", "[redacted]"),
    ("../private/secret", "[redacted]"),
])
def test_object_history_preview(local, monkeypatch, capsys, source, display):
    state, band = local
    monkeypatch.setenv("HOME", str(state.parent))
    target = amended(band, OBJECT=source, MOLECULE="ch3oh 6668")
    amended(band, "control.fits", OBJECT="CepA_HW2", MOLECULE="ch3oh 6668")
    pilot.run("molecule-report")
    execute(state)
    folder, = (state / "index.zip.versions").iterdir()
    before = snapshot(state, band)
    capsys.readouterr()
    simulate(monkeypatch, filters=["--list", "--source", source, "--json"])
    listing = capsys.readouterr().out
    summary, = json.loads(listing)["transactions"]
    assert summary["transaction"] == folder.name and summary["outcome"] == "committed"
    assert summary["sources"] == [display] and summary["matched"] == 1 and summary["files"] == 2
    simulate(monkeypatch, filters=["--show", folder.name, "--source", source.lower(), "--json"])
    inspection = capsys.readouterr().out
    details = json.loads(inspection)
    assert details["available"] and details["eligible"] == 1
    product, = [p for p in details["products"] if p["eligible"]]
    assert product["source"] == display and product["backup_verified"]
    assert product["current_sha256"] == product["new_sha256"] == sha256(target.read_bytes()).hexdigest()
    simulate(monkeypatch, "1", "", filters=["--source", source])
    terminal = capsys.readouterr().out
    assert f"OBJECT {display}" in terminal and "1 eligible" in terminal and "Cancelled" in terminal
    assert "secret" not in listing + inspection + terminal
    assert snapshot(state, band) == before


def test_historical_transition_label(tree, tmp_path, monkeypatch):
    from test_archive_write import pilot_app

    root, index, _ = tree
    registry = tmp_path / "transitions.yaml"
    registry.write_text('"CH3OH 6/7": {sub_cat: m_band, frequency_range: [6652518000, 6684518000]}\n')
    with monkeypatch.context() as patch:
        patch.setenv("RT4_ARCHIVE_TRANSITIONS_FILE", str(registry))
        archive_live.refresh(root, index)
        application = pilot_app(tree, ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=True)
        try:
            user = Client(application)
            item = user.add(change(tmp_path))
            user.review()
            assert user.confirm(item, confirm="replace").status_code == 200
        finally:
            application.extensions["imports"].close()
    entry, = history.discover(root, index)
    assert entry.outcome == "committed" and entry.operation == history.REPLACE
    row, = entry.records
    assert row["dataset"] == dataset_id("cepa", "CH3OH 6/7")
    for incoming in ("subdir/file.fits", r"subdir\file.fits"):
        with pytest.raises(ValueError):
            history.validate_product(dict(row, incoming=incoming), history.REPLACE)
    details = history.preview(root, index, {}, entry, entry.records).details
    product, = details["products"]
    assert product["transition"] == "CH3OH 6/7" and product["backup_verified"]
    assert not details["available"]


def test_history_rejects_unsafe_paths_and_ids(batch):
    state, band, _, folder = batch
    root, index = band.parents[1], state / "index.zip"
    row = history.read_transaction(root, index, folder.name).records[0]
    for destination in ("/private/file.fits", "109.871+2.114/m_band/../file.fits",
                        r"109.871+2.114/m_band/bad\file.fits"):
        with pytest.raises(ValueError):
            history.validate_product(dict(row, destination=destination), history.NORMALIZE)
    with pytest.raises(ValueError):
        history.validate_product(dict(row, backup="../file.fits"), history.NORMALIZE)
    with pytest.raises(ValueError):
        history.validate_product(dict(row, identified_transition="CH3OH 6/7"), history.NORMALIZE)
    for tx in ("../" + folder.name, folder.name[:-1], "g" * 32):
        with pytest.raises(ValueError):
            history.read_transaction(root, index, tx)


def test_unsafe_metadata_never_reaches_history_output(batch, monkeypatch, capsys):
    _, _, _, folder = batch
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_bytes())
    row = data["observations"][0]
    source, transition = "secret\x1b[2J", "line=/private/secret"
    row["identified_transition"] = transition
    row["dataset"] = dataset_id(source, transition)
    for version in (row["previous"], row["new"]):
        version["header"]["OBJECT"] = source
    manifest.write_text(json.dumps(data))
    capsys.readouterr()
    simulate(monkeypatch, filters=["--show", folder.name, "--json"])
    output = capsys.readouterr().out
    product = json.loads(output)["products"][0]
    assert product["source"] == product["transition"] == "[redacted]"
    assert not product["eligible"] and "secret" not in output
    simulate(monkeypatch, "1", "")
    terminal = capsys.readouterr().out
    assert "[redacted]" in terminal and "secret" not in terminal and "\x1b" not in terminal
