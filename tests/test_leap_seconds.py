"""RT4-072 operator, cache and time-scale regressions with no external requests."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
from urllib.error import URLError

from astropy.utils import data, iers
from ncu_salsa_rt4 import AstronomyInitializationError
import pytest

from rt4_online import astronomy, maintenance as jobs, maintenance_config, pilot


class Clock(datetime):
    @classmethod
    def now(cls, tz):
        return cls(2026, 12, 28, tzinfo=timezone.utc) + timedelta(seconds=cls.tick)


def table(expiration):
    return re.sub(r"File expires on .*", "File expires on " + expiration,
                  Path(iers.IERS_LEAP_SECOND_FILE).read_text())


def hashes():
    return {url: sha256(Path(path).read_bytes()).hexdigest() for url, path in data.cache_contents().items()}


@pytest.fixture
def case(tmp_path, monkeypatch, pilot_umask):
    folder = tmp_path / "cache"
    folder.mkdir()
    monkeypatch.setenv("ASTROPY_CACHE_DIR", str(folder))
    monkeypatch.setenv("ASTROPY_CONFIG_DIR", str(tmp_path))
    assert astronomy.get_cache_dir_path() == folder
    monkeypatch.setattr(astronomy, "datetime", Clock)
    monkeypatch.setattr(maintenance_config, "datetime", Clock)
    monkeypatch.setattr(jobs, "now", lambda: Clock.now(timezone.utc))
    Clock.tick = 0
    monkeypatch.setattr(astronomy, "sleep", lambda _: None)
    monkeypatch.setattr(astronomy, "configure_log", lambda _: None)
    monkeypatch.setattr(data.conf, "allow_internet", True)
    required = astronomy.resources()
    leaps = required["leap seconds"][1]
    pair = [required[k][1] for k in ("IERS A", "IERS B")]
    sample = tmp_path / "sample"
    for url in [*pair, leaps, required["DE430"][1], "https://example.invalid/unrelated"]:
        sample.write_text(table("28 December 2024") if url == leaps else "old")
        data.import_file_to_cache(url, str(sample))
    active = Path(data.cache_contents()[leaps])
    root = tmp_path / "fits"
    state = tmp_path / "state"
    monkeypatch.setattr(pilot, "configuration", lambda **kw: dict(RT4_ARCHIVE_ROOT=str(root), RT4_ARCHIVE_STATE=str(state)))
    monkeypatch.chdir(tmp_path)
    case = SimpleNamespace(root=root, folder=folder, leaps=leaps, pair=pair, active=active, requests=[],
                           remote=table("28 June 2027"), initial=hashes(), fail=None, children=[], record=None,
                           run=subprocess.run)
    monkeypatch.setattr(pilot, "running", lambda _: case.record)

    def transfer(url, *, cache, timeout, show_progress):
        case.requests.append(url)
        assert not cache and timeout == 20
        if case.fail == url:
            raise URLError("private details")
        path = tmp_path / f"response-{len(case.requests)}"
        path.write_text(case.remote if url == leaps else "new")
        return str(path)

    def initialize(**paths):
        assert not data.conf.allow_internet and not iers.conf.auto_download
        try:
            expiry = iers.LeapSeconds.open(str(paths.get("leap_seconds", active))).expires.isot
        except Exception as exc:
            raise AstronomyInitializationError("leap seconds", "unreadable") from exc
        return SimpleNamespace(ut1_mjd=(41684, 61770), polar_motion_mjd=(37665, 61371),
                               iers_auto_max_age_days=15, ut1_predictive_start_mjd=61399,
                               leap_seconds_expires=expiry)

    def child(command, **kwargs):
        assert command[:5] == [sys.executable, "-I", "-B", "-m", "rt4_online.astronomy"]
        args = command[5:]
        case.children.append(args)
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", ["astronomy", *args])
            code = astronomy.main()
        if case.fail in ("final", "rollback") and (not args or args[0] == "--result"):
            if case.fail == "final":
                case.fail = None
            code = 1
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(data, "download_file", transfer)
    monkeypatch.setattr(astronomy, "initialize_astronomy", initialize)
    monkeypatch.setattr(subprocess, "run", child)
    yield case
    assert not list(tmp_path.glob("response-*"))


def test_independent_updates_and_health(case, capsys):
    cfg = jobs.settings()
    cfg.update(astronomy_update_enabled=True, astronomy_check_enabled=True, min_free_bytes=1)
    pilot.run("check-astronomy")
    assert "expired 2024-12-28" in capsys.readouterr().out
    assert not case.requests and hashes() == case.initial
    assert jobs.run(cfg, "check-astronomy")["error"] == "ASTRONOMY_INVALID"
    assert not case.requests and hashes() == case.initial
    case.fail = case.leaps
    Clock.tick += 1
    updated = jobs.run(cfg, "update-astronomy")
    assert case.requests == case.pair
    assert updated["warnings"] == ["LEAPS_EXPIRED"] and updated["status"] == "WARNING"
    assert updated["resources"]["leap seconds"] == "ERROR" and updated["errors"] == 0
    assert updated["changed"] == ["IERS A", "IERS B"] and updated["ut1_mjd"][1] == 61770
    assert updated["success"] == jobs.now().isoformat()
    after_pair = hashes()
    assert {url for url in after_pair if case.initial[url] != after_pair[url]} == set(case.pair)
    case.requests.clear()
    pilot.run("update-astronomy")
    assert case.requests == case.pair and hashes() == after_pair
    updated = jobs.read(cfg, "update-astronomy")
    assert updated["source"] == "manual" and updated["unchanged"]
    status = jobs.run(cfg, "status")
    assert status["expires"] == "2024-12-28" and "./start_archive.sh update-leap-seconds" in status["action"]

    Clock.tick += 1
    case.requests.clear()
    with pytest.raises(SystemExit):
        pilot.run("update-leap-seconds")
    out = capsys.readouterr().out
    assert "leap seconds download failed" in out and "private details" not in out
    assert case.requests == [case.leaps] * 2 and hashes() == after_pair
    case.fail = case.pair[0]
    case.record = dict(root=str(case.root), birth=123)
    case.requests.clear()
    pilot.run("update-leap-seconds")
    out = capsys.readouterr().out
    assert "RELOAD_REQUIRED" in out and "Save active sessions" in out and "Historical" in out
    assert case.requests == [case.leaps] and case.active.read_text() == case.remote
    after = hashes()
    assert {url for url in after if after_pair[url] != after[url]} == {case.leaps}
    assert jobs.read(cfg, "update-astronomy") == updated
    for job in ("status", "health"):
        cfg["health_check_enabled"] = True
        report = jobs.run(cfg, job)
        assert report["expires"] == "2027-06-28" and report["resources"]["leap seconds"] == "OK"
        assert "LEAPS_EXPIRED" not in report["warnings"] and report["reload"] == "RELOAD_REQUIRED"

    case.record["birth"] += 1
    case.requests.clear()
    previous = case.active.stat()
    pilot.run("update-leap-seconds")
    out = capsys.readouterr().out
    assert "UNCHANGED" in out and "RELOAD_REQUIRED" not in out
    assert case.active.stat().st_ino == previous.st_ino and case.active.stat().st_mtime_ns == previous.st_mtime_ns
    assert jobs.run(cfg, "status")["reload"] == "NOT_REQUIRED"
    assert jobs.read(cfg, "update-astronomy")["success"] == updated["success"]
    assert jobs.run(cfg, "check-astronomy")["status"] == "OK"
    assert case.requests == [case.leaps] and hashes() == after


def test_manual_without_maintenance(case, capsys):
    cfg = jobs.settings()
    assert jobs.run(cfg, "update-astronomy")["status"] == "DISABLED"
    pilot.run("update-leap-seconds")
    assert "No worker reload required" in capsys.readouterr().out
    assert not jobs.read(cfg, "update-astronomy") and not jobs.read(cfg, "check-astronomy")
    assert jobs.run(cfg, "status")["jobs"]["update-astronomy"] == "DISABLED"
    assert case.requests == [case.leaps]


def maintenance_file(text):
    config = maintenance_config.CONFIG
    config.parent.mkdir(exist_ok=True)
    config.write_text(text)
    config.chmod(0o600)


@pytest.mark.parametrize("limits,expected_limit,warnings", [
    ("prediction_days = 1\npolar_lag_days = 5", 1, ["STALE_PREDICTIONS", "POLAR_COVERAGE"]),
    ("prediction_days = 1", 1, ["STALE_PREDICTIONS"]),
    ("polar_lag_days = 5", 15, ["POLAR_COVERAGE"]),
    ("prediction_days = 3\npolar_lag_days = 31", 3, []),
    ("", 15, []),
])
def test_manual_update_keeps_configured_iers_warnings(case, capsys, limits, expected_limit, warnings):
    case.root.mkdir()
    maintenance_file("astronomy_update_enabled = true\nmin_free_bytes = 1\n" + limits)
    case.active.write_text(case.remote)
    cfg = jobs.settings()
    job = "update-astronomy"
    scheduled = jobs.run(cfg, job)
    assert scheduled["age_days"] == 3 and scheduled["limit_days"] == expected_limit
    assert scheduled["warnings"] == warnings
    capsys.readouterr()
    pilot.run(job)
    output = capsys.readouterr().out
    assert f"{expected_limit}-day prediction limit" in output
    assert f"{cfg['polar_lag_days']}-day polar motion lag limit" in output
    assert all(f"[WARN] {code}" in output for code in warnings)
    manual = jobs.read(cfg, job)
    assert manual["source"] == "manual" and manual["unchanged"]
    assert manual["limit_days"] == scheduled["limit_days"]
    assert manual["warnings"] == scheduled["warnings"]
    assert manual["resources"] == scheduled["resources"]
    assert manual.get("notification") == ("JOURNAL_ONLY" if warnings else None)
    status = jobs.run(cfg, "status")
    assert not status["errors"] and status["warnings"] == warnings
    assert case.requests == case.pair * 2


def test_direct_iers_update_without_maintenance_file(case):
    pilot.run("update-astronomy")
    cfg = jobs.settings()
    result = jobs.read(cfg, "update-astronomy")
    assert result["source"] == "manual" and result["limit_days"] == 15
    assert result["warnings"] == ["LEAPS_EXPIRED"] and result["notification"] == "JOURNAL_ONLY"
    assert not maintenance_config.CONFIG.exists() and not jobs.uses_storage(cfg)
    assert case.requests == case.pair


def test_manual_iers_notification_with_scheduled_update_disabled(case, tmp_path, monkeypatch):
    case.root.mkdir()
    case.active.write_text(case.remote)
    hook = tmp_path / "notify"
    hook.write_text("#!/bin/sh\ncat >> alerts\necho >> alerts\n")
    hook.chmod(0o700)
    child = subprocess.run

    def dispatch(command, **kwargs):
        if command == [str(hook)]:
            return case.run(command, **kwargs)
        return child(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", dispatch)
    maintenance_file(f'astronomy_update_enabled = false\nmin_free_bytes = 1\nprediction_days = 1\n'
                     f'notify = "{hook}"\nrecipient = "local-sink"\n')
    cfg = jobs.settings()
    job = "update-astronomy"
    assert jobs.run(cfg, job)["status"] == "DISABLED"
    assert not case.requests and not Path("alerts").exists()
    pilot.run(job)
    result = jobs.read(cfg, job)
    assert result["status"] == "WARNING" and result["notification"] == "SENT"
    status = jobs.run(cfg, "status")
    assert not status["errors"] and status["jobs"][job] == "DISABLED"
    assert status["iers_update"]["source"] == "manual"
    assert status["warnings"] == ["STALE_PREDICTIONS"]
    maintenance_file(f'notify = "{hook}"\nrecipient = "local-sink"\n')
    pilot.run(job)
    clean = jobs.read(cfg, job)
    assert clean["status"] == "UNCHANGED" and "notification" not in clean
    alert, = map(json.loads, Path("alerts").read_text().splitlines())
    assert alert["recipient"] == "local-sink" and alert["job"] == job
    assert alert["warnings"] == status["warnings"] and case.requests == case.pair * 2
    maintenance_file(f'polar_lag_days = 5\nnotify = "{hook}"\nrecipient = "local-sink"\n')
    hook.write_text("#!/bin/sh\nexit 1\n")
    Clock.tick += 1
    with pytest.raises(ValueError, match="notification"):
        pilot.run(job)
    failed = jobs.read(cfg, job)
    assert failed["notification"] == "FAILED" and failed["success"] > clean["success"]
    assert failed["status"] == "WARNING" and failed["errors"] == 0
    assert failed["warnings"] == ["POLAR_COVERAGE"] and case.requests == case.pair * 3


def test_invalid_iers_limits_do_not_silently_replace_last_result(case):
    cfg = jobs.settings()
    job = "update-astronomy"
    prior = dict(status="WARNING", warnings=["STALE_PREDICTIONS"])
    jobs.save(cfg, job, prior)
    maintenance_file("prediction_days = 0")
    with pytest.raises(ValueError, match="INVALID_LIMIT"):
        pilot.run(job)
    assert not case.requests and jobs.read(cfg, job) == prior


def test_manual_success_repairs_scheduled_failure(case, monkeypatch):
    cfg = jobs.settings()
    cfg.update(astronomy_update_enabled=True, health_check_enabled=True, min_free_bytes=1)
    case.record = dict(root=str(case.root), birth=123)
    job = "update-astronomy"
    jobs.save(cfg, job, dict(status="OK", success="2025-01-01T00:00:00+00:00"))
    assert "source" not in jobs.run(cfg, "status")["iers_update"]
    case.fail = case.pair[0]
    failed = jobs.run(cfg, job)
    assert failed["source"] == "maintenance" and failed["status"] == "ERROR"
    assert "download failed" in failed["failure_reason"] and failed["offline_ok"]
    assert "FAILED_UPDATE_ASTRONOMY" in jobs.run(cfg, "status")["warnings"]
    Clock.tick += 1
    case.fail = None
    case.requests.clear()
    pilot.run(job)
    assert case.requests == case.pair
    for name in ("health", "status"):
        status = jobs.run(cfg, name)
        assert status["iers_update"]["source"] == "manual"
        assert status["iers_update"]["changed"] == ["IERS A", "IERS B"]
        assert status["reload"] == "RELOAD_REQUIRED"
        assert not any("UPDATE_ASTRONOMY" in warning for warning in status["warnings"])
    assert case.requests == case.pair
    Clock.tick += 1
    pilot.run(job)
    prior = jobs.read(cfg, job)
    assert prior["unchanged"] and prior["success"] == jobs.now().isoformat()
    with pilot.lock(cfg["state"] / "operation.lock"), pytest.raises(ValueError, match="busy"):
        pilot.run(job)
    assert jobs.read(cfg, job) == prior
    cfg["astronomy_update_enabled"] = False
    status = jobs.run(cfg, "status")
    assert status["jobs"][job] == "DISABLED" and status["iers_update"]["source"] == "manual"
    assert case.requests == case.pair * 2
    Clock.tick += 1
    case.fail = case.pair[-1]
    with pytest.raises(ValueError, match="IERS_UPDATE_FAILED"):
        pilot.run(job)
    assert jobs.read(cfg, job)["success"] == prior["success"]
    assert "FAILED_MANUAL_IERS_UPDATE" in jobs.run(cfg, "status")["warnings"]
    monkeypatch.setattr(pilot, "astronomy", lambda *a, **kw: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        pilot.run(job)
    interrupted = jobs.read(cfg, job)
    assert interrupted["success"] == prior["success"] and interrupted["error"] == "INTERRUPTED"


@pytest.mark.parametrize("damage", ["identical expired", "expired", "today", "regressed", "malformed", "no expiry",
                                   "missing first", "truncated", "offset", "backdated", "nonfinite", "calendar", "order"])
def test_candidate_rejections(case, damage, capsys):
    rows = case.remote.splitlines()
    start = next(i for i, row in enumerate(rows) if row.strip() and not row.startswith("#"))
    if damage == "identical expired":
        case.remote = case.active.read_text()
    elif damage == "expired":
        case.remote = table("28 December 2025")
    elif damage == "today":
        case.remote = table("28 December 2026")
    elif damage == "regressed":
        case.active.write_text(table("28 June 2028"))
    elif damage == "malformed":
        case.remote = "<html>private diagnostics</html>"
    elif damage == "no expiry":
        case.remote = case.remote.replace("File expires on", "Missing")
    elif damage == "missing first":
        case.remote = "\n".join(rows[:start] + rows[start + 1:])
    elif damage == "truncated":
        case.remote = "\n".join(rows[:-1])
    elif damage == "backdated":
        case.remote += f"58849.0 1 1 2020 {int(rows[-1].split()[-1]) + 1}\n"
    else:
        entries = [row.split() for row in rows[start:]]
        if damage == "offset":
            for entry in entries:
                entry[-1] = str(int(entry[-1]) + 1)
        elif damage == "nonfinite":
            entries[-1][-1] = "nan"
        elif damage == "calendar":
            entries[-1][0] = entries[0][0]
        else:
            entries[-1][:-1] = entries[0][:-1]
        case.remote = "\n".join(rows[:start] + [" ".join(row) for row in entries])
    previous = hashes()
    with pytest.raises(astronomy.Unavailable):
        astronomy.update(case.root, None, leaps=True)
    out = capsys.readouterr().out
    assert "[ERROR]" in out and "UNCHANGED" not in out and "private" not in out
    assert case.requests == [case.leaps] and hashes() == previous
    assert not (case.folder / astronomy.LEAPS_PENDING).exists()


@pytest.mark.parametrize("missing", [False, True])
def test_setup_required(case, missing):
    if missing:
        case.active.unlink()
    else:
        case.active.write_text("invalid")
    with pytest.raises(astronomy.Unavailable, match="leap seconds.*setup-astronomy"):
        astronomy.update(case.root, None, leaps=True)
    assert not case.requests and case.active.exists() != missing


@pytest.mark.parametrize("failure", ["write", "removed", "final", "rollback", "interrupt"])
def test_publication_recovery(case, failure, monkeypatch, capsys):
    case.fail = failure
    publish = astronomy.publish
    pending = case.folder / astronomy.LEAPS_PENDING

    def interrupted(url, path):
        assert url == case.leaps and (pending / "leap seconds").exists()
        if path.parent != pending and failure == "removed":
            case.active.unlink()
            raise OSError("old entry removed")
        publish(url, path)
        if path.parent != pending:
            if failure == "write":
                raise OSError("after import")
            if failure == "interrupt":
                raise KeyboardInterrupt

    monkeypatch.setattr(astronomy, "publish", interrupted)
    with pytest.raises(KeyboardInterrupt if failure == "interrupt" else astronomy.Unavailable) as error:
        astronomy.update(case.root, None, leaps=True)
    assert case.requests == [case.leaps] and hashes() == case.initial
    assert case.children[-1] == []
    if failure == "rollback":
        assert "Rollback failed" in str(error.value)
        assert (pending / "leap seconds").read_bytes() == case.active.read_bytes()
        with pytest.raises(astronomy.Unavailable, match="Interrupted"):
            with astronomy.publication(case.folder):
                pytest.fail("reader admitted with recovery pending")
        with pytest.raises(astronomy.Unavailable, match="Interrupted"):
            astronomy.prepare(True, case.root)
    else:
        assert not pending.exists() and "[ROLLBACK]" in capsys.readouterr().out


def test_salsa_historical_boundaries(case):
    astronomy.update(case.root, None, leaps=True)
    # Use real packaged Earth orientation tables. Only the 120 MB kernel
    # coverage probe is replaced, as time-scale conversions need no ephemeris.
    env = {"ASTROPY_CACHE_DIR": str(case.folder), "ASTROPY_CONFIG_DIR": str(case.folder.parent),
           "HOME": str(case.folder.parent)}
    case.run([sys.executable, "-I", "-B", "-c", """
from astropy.time import Time
from astropy.utils import data, iers
import numpy as np
from ncu_salsa_rt4 import astronomy
from ncu_salsa_rt4._fits_metadata import validate_utc_second

data.conf.allow_internet = iers.conf.auto_download = False
astronomy._de430_coverage = lambda path: (0, 0)
info = astronomy.initialize_astronomy(iers_a=iers.IERS_A_FILE, iers_b=iers.IERS_B_FILE)
assert info.leap_seconds_expires == '2027-06-28'
for day, following in [('1998-12-31','1999-01-01'), ('2015-06-30','2015-07-01'), ('2016-12-31','2017-01-01')]:
    stamps = [day+'T23:59:59', day+'T23:59:60', following+'T00:00:00']
    for stamp in stamps:
        validate_utc_second(stamp)
    utc = Time(stamps, scale='utc')
    for scale in [utc.tai, utc.tt]:
        np.testing.assert_allclose((scale[1:] - scale[:-1]).sec, [1., 1.], atol=1e-10, rtol=0)
        assert (scale.utc.isot == utc.isot).all()
"""], env=env, check=True, timeout=30)


def test_iers_history_matrix(case, tmp_path):
    """RT4-114. The service and interactive maintenance use the same job."""
    case.root.mkdir()
    case.active.write_text(case.remote)
    job = "update-astronomy"
    missed = "MISSED_UPDATE_ASTRONOMY"

    def profile(enabled):
        maintenance_file(f"astronomy_update_enabled = {str(enabled).lower()}\n"
                         "astronomy_check_enabled=true\nhealth_check_enabled=true\nmin_free_bytes=1\n")
        return jobs.settings()

    def verify(status, source, success, *, disabled=False, overdue=False):
        cfg = jobs.settings()
        saved = jobs.read(cfg, job)
        if status == "NEVER":
            assert not saved
        else:
            assert saved["source"] == source and saved["status"] == status
            assert saved["success"] == success and saved["finished"] >= success
        for name in ("status", "health"):
            report = jobs.run(cfg, name)
            assert not report["errors"]
            assert report["jobs"][job] == ("DISABLED" if disabled else status)
            assert (missed in report["warnings"]) == overdue
            if saved:
                for key in ("success", "source", "started", "finished", "status"):
                    assert report["iers_update"][key] == saved[key]
            assert jobs.read(cfg, job) == saved
        return saved

    cfg = profile(True)
    assert jobs.run(cfg, "check-astronomy")["status"] == "OK"
    verify("NEVER", None, None, overdue=True)
    for result in ("OK", "UNCHANGED"):
        Clock.tick += 1
        pilot.run(job)
        verify(result, "manual", jobs.now().isoformat())
    Clock.tick += 1
    assert jobs.run(cfg, job)["status"] == "UNCHANGED"
    success = jobs.now().isoformat()
    verify("UNCHANGED", "maintenance", success)
    Clock.tick += 1
    case.fail = case.pair[0]
    assert jobs.run(cfg, job)["status"] == "ERROR"
    failed = verify("ERROR", "maintenance", success)
    assert failed["offline_ok"] and failed["started"] > success
    assert "private details" not in json.dumps(failed)
    case.fail = None
    cfg = profile(False)
    assert jobs.run(cfg, job)["status"] == "DISABLED"
    assert verify("ERROR", "maintenance", success, disabled=True) == failed
    Clock.tick += 1
    pilot.run(job)
    success = jobs.now().isoformat()
    manual = verify("UNCHANGED", "manual", success, disabled=True)
    Clock.tick += 1
    pilot.run("update-leap-seconds")
    assert jobs.read(cfg, "leap-seconds")
    assert verify("UNCHANGED", "manual", success, disabled=True) == manual
    cfg = profile(True)
    Clock.tick += 1
    jobs.run(cfg, "check-astronomy")
    assert verify("UNCHANGED", "manual", success) == manual
    # Fresh interpreter reads the same persisted record without a transfer.
    code = ("import json,sys; from pathlib import Path; from rt4_online.maintenance_config import read; "
            "print(json.dumps(read({'folder': Path(sys.argv[1])}, 'update-astronomy')))")
    fresh = case.run([sys.executable, "-I", "-c", code, str(cfg["folder"])],
                     check=True, capture_output=True, timeout=30)
    assert json.loads(fresh.stdout) == manual
    Clock.tick += jobs.DEADLINES[job] * 3600
    assert verify("UNCHANGED", "manual", success, overdue=True) == manual
