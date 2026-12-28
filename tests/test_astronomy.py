"""Small controlled cache fixtures. No network or operator resources required."""

from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.error import URLError

from astropy.utils import data, iers
from ncu_salsa_rt4 import AstronomyInitializationError
import pytest

from rt4_online import astronomy
from rt4_online.ssddr import worker


@pytest.fixture
def cache(tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    folder.mkdir()
    monkeypatch.setenv("ASTROPY_CACHE_DIR", str(folder))
    assert astronomy.get_cache_dir_path() == folder
    downloads = []
    required = astronomy.resources()

    def initialize(**paths):
        assert not data.conf.allow_internet and not iers.conf.auto_download
        cached = data.cache_contents(on_missing="ignore")
        for label, (name, url) in required.items():
            path = paths.get(name, cached.get(url))
            if not path or not Path(path).exists() or Path(path).read_text() != url:
                raise AstronomyInitializationError(label, "invalid or absent")
        return SimpleNamespace(ut1_mjd=(0, 99999), polar_motion_mjd=(0, 99999), iers_auto_max_age_days=None,
                               ut1_predictive_start_mjd=60000,
                               leap_seconds_expires="2100-01-01T00:00:00.000")

    def download(url, *, cache, timeout, show_progress):
        assert not cache and timeout == 20 and not show_progress
        downloads.append(url)
        path = tmp_path / f"part-{len(downloads)}"
        path.write_text(url)
        return str(path)

    monkeypatch.setattr(astronomy, "initialize_astronomy", initialize)
    monkeypatch.setattr(data, "download_file", download)
    monkeypatch.setattr(astronomy, "sleep", lambda seconds: None)
    with data.conf.set_temp("allow_internet", True):
        yield folder, downloads


def test_cold_warm_partial_corrupt_and_stale(cache, tmp_path, capsys):
    folder, downloads = cache
    root = tmp_path / "archive"
    with pytest.raises(astronomy.Unavailable, match="IERS A"):
        astronomy.prepare(False, None)
    assert not list(folder.iterdir()) and not downloads
    assert astronomy.prepare(True, root)
    urls = [url for name, url in astronomy.resources().values()]
    assert downloads == urls
    assert not list(tmp_path.glob("part-*"))
    files = {url: Path(file) for url, file in data.cache_contents().items()}
    assert set(files) == set(urls)
    kernel = files[urls[-1]]
    original = kernel.stat()
    with data.conf.set_temp("allow_internet", False):
        assert not astronomy.prepare(False, None)
        assert not astronomy.prepare(True, root)
    assert downloads == urls
    files[urls[1]].unlink()
    files[urls[2]].write_text("truncated")
    with pytest.raises(astronomy.Unavailable, match="IERS B"):
        astronomy.prepare(False, None)
    assert astronomy.prepare(True, root)
    assert downloads == urls + urls[1:3]
    assert kernel.stat().st_ino == original.st_ino and kernel.stat().st_mtime_ns == original.st_mtime_ns
    kernel.write_text("invalid SPK")
    assert astronomy.prepare(True, root)
    assert downloads == urls + urls[1:]
    astronomy.check_staleness(SimpleNamespace(ut1_mjd=(0, 50000), iers_auto_max_age_days=30,
                                             ut1_predictive_start_mjd=49000,
                                             leap_seconds_expires="2020-01-01T00:00:00.000"))
    out = capsys.readouterr().out
    assert "[WARN] IERS A" in out and "expired" in out


def test_failed_repair_preserves_cache(cache, tmp_path, monkeypatch):
    folder, downloads = cache
    root = tmp_path / "archive"
    assert astronomy.prepare(True, root)
    kernel = Path(data.cache_contents()[astronomy._DE430_URL])
    kernel.write_text("bad")
    before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def interrupted(url, **kwargs):
        downloads.append(url)
        raise URLError("private proxy diagnostics")

    monkeypatch.setattr(data, "download_file", interrupted)
    with pytest.raises(astronomy.Unavailable, match="DE430 download failed") as caught:
        astronomy.prepare(True, root)
    assert "private" not in str(caught.value)
    assert downloads[-2:] == [astronomy._DE430_URL] * 2
    partial = tmp_path / "incomplete"
    partial.write_text("interrupted payload")
    monkeypatch.setattr(data, "download_file", lambda *args, **kwargs: str(partial))
    with pytest.raises(astronomy.Unavailable, match="DE430 download failed SALSA validation"):
        astronomy.prepare(True, root)
    assert not partial.exists()
    assert before == {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_concurrent_setup_and_protected_tree(cache, tmp_path):
    folder, downloads = cache
    with astronomy.cache_lock(folder):
        with pytest.raises(astronomy.Unavailable, match="already running"):
            astronomy.prepare(True, tmp_path / "archive")
    with pytest.raises(astronomy.Unavailable, match="outside"):
        astronomy.prepare(True, tmp_path)
    assert not downloads


def test_snapshot_worker_keeps_separate_merge_table(tmp_path, monkeypatch):
    selected = {}
    monkeypatch.setattr(worker, "initialize_astronomy", lambda **paths: selected.update(paths))
    monkeypatch.setattr(worker, "prepare_review", lambda *args, **kwargs: None)
    monkeypatch.chdir(tmp_path)
    Path("tuning.json").write_text('{"mode":"on-off","rest_policy":"native"}')
    monkeypatch.setattr(sys, "argv", ["worker", "prepare", str(tmp_path)])
    assert worker.main() == 0
    assert selected == {
        "iers_a": tmp_path / "finals2000A.all", "iers_b": tmp_path / "eopc04.1962-now",
        "ut1_iers_b": tmp_path / "bundled-eopc04.1962-now", "leap_seconds": tmp_path / "Leap_Second.dat",
        "de430": tmp_path / "de430.bsp",
    }


@pytest.fixture
def old_tables(cache, tmp_path, monkeypatch):
    folder, downloads = cache
    root = tmp_path / "fits"
    assert astronomy.prepare(True, root)
    urls = downloads[:2]
    downloads.clear()
    files = {url: Path(path) for url, path in data.cache_contents().items()}
    for url in urls:
        files[url].write_text("old")
    original = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    today = astronomy.datetime.now(astronomy.timezone.utc).timestamp() / 86400 + 40587
    case = SimpleNamespace(folder=folder, root=root, urls=urls, files=files, downloads=downloads,
                           original=original, checks=[], regression=None, failure=None)

    def initialize(**paths):
        assert not data.conf.allow_internet and not iers.conf.auto_download
        ends = []
        for label, (name, url) in astronomy.resources().items():
            path = paths.get(name, files[url])
            if not path.is_file():
                raise AstronomyInitializationError(label, "missing")
            value = path.read_text()
            if value not in (url, "old") or (paths and case.failure == label):
                raise AstronomyInitializationError(label, "invalid")
            end = 99998 if value == "old" else 99999
            ends.append(99997 if paths and case.regression == label else end)
        return SimpleNamespace(ut1_mjd=(41684, ends[0]), polar_motion_mjd=(37665, ends[1]),
                               ut1_predictive_start_mjd=today - (45 if ends[0] == 99998 else 2),
                               iers_auto_max_age_days=30,
                               leap_seconds_expires="2100-01-01T00:00:00.000")

    def child(command):
        assert command[:5] == [sys.executable, "-I", "-B", "-m", "rt4_online.astronomy"]
        case.checks.append(command[5:])
        with pytest.raises(astronomy.Unavailable, match="already running"):
            with astronomy.cache_lock(folder):
                pytest.fail("unlocked during verification")
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", ["astronomy", *command[5:]])
            result = astronomy.main()
        if case.failure == "final" and not command[5:]:
            case.failure = None  # The restored pair must pass its own fresh check.
            result = 1
        return SimpleNamespace(returncode=result)

    monkeypatch.setattr(astronomy, "initialize_astronomy", initialize)
    monkeypatch.setattr(astronomy.subprocess, "run", child)
    yield case
    assert not list(tmp_path.glob("part-*"))
    assert set(downloads) <= set(urls)


@pytest.mark.parametrize("changed", [0, 1, 2])
def test_forced_update(old_tables, changed, capsys, monkeypatch):
    case = old_tables
    original = data.download_file

    def transfer(url, **kwargs):
        path = Path(original(url, **kwargs))
        if url in case.urls[changed:]:
            path.write_text("old")
        return str(path)

    monkeypatch.setattr(data, "download_file", transfer)
    untouched = {path: path.stat().st_ino for url, path in case.files.items() if url not in case.urls[:changed]}
    assert not astronomy.prepare(True, case.root)
    assert not case.downloads
    capsys.readouterr()
    astronomy.update(case.root, None)
    assert case.downloads == case.urls
    assert len(case.checks) == 2 and case.checks[0][0] == "--candidate" and case.checks[1] == []
    for url, path in case.files.items():
        assert path.read_text() == ("old" if url in case.urls[changed:] else url)
    assert all(path.stat().st_ino == inode for path, inode in untouched.items())
    output = capsys.readouterr().out
    for text in ("UT1 MJD", "polar motion MJD", "prediction age", "leap seconds expire",
                 str(case.folder), "offline astronomy initialization verified"):
        assert output.count(text) == 2
    assert output.count("predictions exceed") == (1 if changed else 2)
    assert ("restart the pilot" if changed else "Cache unchanged") in output


@pytest.mark.parametrize("failure", ["corrupt", "offline", "timeout", "disabled", "UT1", "polar",
                                     "SALSA", "second", "final", "busy", "archive"])
def test_update_failure_preserves_both(old_tables, failure, monkeypatch, capsys):
    case = old_tables
    if failure in ("corrupt", "offline", "timeout"):
        def download(url, **kwargs):
            case.downloads.append(url)
            if failure == "corrupt":
                path = case.folder.parent / f"part-{len(case.downloads)}"
                path.write_bytes(b"truncated")
                return str(path)
            raise TimeoutError() if failure == "timeout" else URLError("unreachable")

        monkeypatch.setattr(data, "download_file", download)
    elif failure == "disabled":
        monkeypatch.setattr(data.conf, "allow_internet", False)
    elif failure in ("UT1", "polar"):
        case.regression = "IERS A" if failure == "UT1" else "IERS B"
    elif failure == "SALSA":
        case.failure = "IERS B"
    elif failure == "second":
        original = data.import_file_to_cache

        def write(url, filename):
            path = original(url, filename)
            if url == case.urls[1] and Path(filename).read_text() == url:
                raise OSError("failure after replacement")
            return path

        monkeypatch.setattr(data, "import_file_to_cache", write)
    elif failure == "final":
        case.failure = "final"
    elif failure == "archive":
        case.root = case.folder.parent
    if failure == "busy":
        with astronomy.cache_lock(case.folder), pytest.raises(astronomy.Unavailable, match="already running"):
            astronomy.update(case.root, None)
    else:
        with pytest.raises(astronomy.Unavailable) as error:
            astronomy.update(case.root, None)
        output = capsys.readouterr().out + str(error.value)
        if failure in ("second", "final"):
            assert "[ROLLBACK]" in output and len(case.checks) == (3 if failure == "final" else 2)
        elif failure in ("UT1", "polar"):
            assert "coverage regressed" in output
        elif failure in ("corrupt", "SALSA"):
            assert "failed offline SALSA validation" in output
        elif failure in ("timeout", "offline"):
            assert case.downloads == [case.urls[0]] * 2
    if failure in ("busy", "archive", "disabled"):
        assert not case.downloads
    assert case.original == {path: path.read_bytes() for path in case.folder.rglob("*") if path.is_file()}


def test_worker_waits_only_for_publication(cache, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    folder, _ = cache
    astronomy.prepare(True, tmp_path / "fits")
    initialized = Event()
    reducing = Event()
    release = Event()
    monkeypatch.setattr(worker, "initialize_astronomy", lambda: initialized.set())
    (tmp_path / "tuning.json").write_text('{"mode":"on-off","rest_policy":"native"}')

    def reduce(*args, **kwargs):
        reducing.set()
        assert release.wait(5)

    monkeypatch.setattr(worker, "prepare_review", reduce)
    with ThreadPoolExecutor() as pool:
        with astronomy.publication(folder, writer=True):
            task = pool.submit(worker.prepare, tmp_path, None)
            assert not initialized.wait(0.1)
        assert reducing.wait(5)
        with astronomy.publication(folder, writer=True):
            assert not task.done()
            release.set()
        assert task.result() == 0
    (folder / ".rt4-iers-pending").mkdir()
    initialized.clear()
    assert worker.prepare(tmp_path, None) == 3 and not initialized.is_set()


def test_machine_result_and_failed_update(old_tables, tmp_path, monkeypatch):
    import json
    from rt4_online import maintenance

    case = old_tables
    output = tmp_path / "result"
    astronomy.prepare(False, None, output)
    info = json.loads(output.read_bytes())
    assert maintenance.assess(maintenance.DEFAULTS, info) == ["STALE_PREDICTIONS"]
    astronomy.update(case.root, None, output)
    assert json.loads(output.read_bytes())["changed"] == ["IERS A", "IERS B"]
    case.files[astronomy._DE430_URL].unlink()
    monkeypatch.setattr(sys, "argv", ["astronomy", "--result", str(output), "--reader"])
    assert astronomy.main() == 1
    assert json.loads(output.read_bytes())["resources"]["DE430"] == "ERROR"
