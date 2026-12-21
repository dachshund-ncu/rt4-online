"""Small controlled cache fixtures. No network or operator resources required."""

from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.error import URLError

from astropy.utils import data, iers
from ncu_salsa_rt4 import AstronomyInitializationError
import pytest

from rt4_simple_fits_viewer import astronomy
from rt4_simple_fits_viewer.ssddr import worker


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
                               leap_seconds_expires="2100-01-01T00:00:00.000")

    def download(url, *, cache, timeout, show_progress):
        assert not cache and timeout > 0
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
