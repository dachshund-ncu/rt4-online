"""Local WSGI and Linux operator checks. No external interface is bound."""

import errno
from http.cookiejar import CookieJar
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from time import monotonic, sleep
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

import pytest

from rt4_online import cli, create_app, operations, pilot as manager
from rt4_online.network import Listener
from test_archive import entries, pilot as pilot
from test_viewer import SAMPLES, amended


@pytest.mark.parametrize("host,allow,cidrs", [
    ("0.0.0.0", False, None), ("192.0.2.1", False, None), ("foo", True, None),
    ("127.0.0.1", False, "127.0.0.0/8"), ("::", True, None), ("::ffff:127.0.0.1", True, None),
    ("0.0.0.0", True, "::1/128"), ("0.0.0.0", True, "192.0.2.3/24"),
    ("0.0.0.0", True, "invalid"), ("0.0.0.0", True, "127.0.0.1/32,"),
])
def test_bad_listener(host, allow, cidrs):
    with pytest.raises(ValueError):
        Listener.configure(host, 8090, allow, cidrs)


def test_cli_network_requires_opt_in(monkeypatch, capsys):
    for arguments in (["--integrated", "--host", "0.0.0.0"],
                      ["--integrated", "--host", "0.0.0.0", "--allowed-hosts", "pilot"],
                      ["--allowed-hosts", "pilot"], ["--integrated", "--allowed-hosts", "*"],
                      ["--integrated", "--host", "0.0.0.0", "--allow-net"],
                      ["--integrated", "--allow-network", "local.fits"], ["--allow-network"]):
        monkeypatch.setattr(sys, "argv", ["rt4fv", *arguments])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        message = capsys.readouterr().err
        assert exc.value.code == 2 and "error:" in message
        if "--allow-net" in arguments:
            assert "Spell out" in message


@pytest.mark.parametrize("names", [
    "", " ", "pilot,", ",pilot", "pilot,,other", "*", "*.example.org", ".example.org", "pilot.",
    "https://pilot", "pilot/path", "user@pilot", "pilot?q", "pilot#ref", "pilot:8090",
    "pilot\r\nX-Test: value", "pilot\t", "pi\x00lot", "pi lot", "p_il_ot", "-pilot", "pilot-",
    "münchen", "a" * 64, ".".join(["a" * 63] * 4), "127.0.0.1", "127.1", "0x7f000001", "[::1]",
])
def test_invalid_allowed_hosts(names):
    with pytest.raises(ValueError, match="allowed-hosts"):
        Listener.configure("127.0.0.1", 8090, allowed_hosts=names)


def test_allowed_hosts_are_exact_and_origin_specific(pilot, tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: pytest.fail("unexpected DNS lookup"))
    listener = Listener.configure("192.0.2.10", 8090, True, "192.0.2.0/24",
                                  " DachStud, dachstud , Dachstud.Example.ORG ")
    assert listener.allowed_hosts == ("dachstud", "dachstud.example.org")
    assert listener.probe_address() == "192.0.2.10"
    app = create_app(config={
        **pilot, "INTEGRATED": True, "INTEGRATED_LISTENER": listener, "SSDDR_CALIBRATION_REFRESH": False,
        "SSDDR_WORKSPACE_DIR": tmp_path / "work", "SSDDR_CALIBRATION_CACHE_DIR": tmp_path / "tables",
    })
    client = app.test_client()
    peer = {"REMOTE_ADDR": "192.0.2.22"}
    for path in ("/", "/archive", "/viewer", "/ssddr/", "/ssddr/static/review.js"):
        for name in ("192.0.2.10", "dachstud", "DaChStUd", "dachstud.example.org"):
            host = f"{name}:8090"
            headers = {"Host": host, "Origin": "http://" + host, "Referer": "http://" + host + "/",
                       "X-Forwarded-Host": "foreign.invalid", "Forwarded": "host=foreign.invalid"}
            assert client.get(path, headers=headers, environ_overrides=peer).status_code == 200
        denied = {"REMOTE_ADDR": "203.0.113.1"}
        assert client.get(path, environ_overrides=denied, headers={
            "Host": "dachstud:8090", "X-Forwarded-For": "192.0.2.22"}).status_code == 403
    for host in ("other:8090", "dachstud", "dachstud:8091", "dachstud:08090", "dachstud.example.invalid:8090",
                 "sub.dachstud.example.org:8090", "evildachstud:8090", "dachstud.:8090", "user@dachstud:8090",
                 "dachstud:8090/path", "dachstud:8090,other:8090", "dachstud:8090:8090", "dachstud:8090 "):
        assert client.get("/", environ_overrides=peer, headers={
            "Host": host, "X-Forwarded-Host": "dachstud:8090", "Forwarded": "host=dachstud:8090"}).status_code == 400
    for foreign in ("http://192.0.2.10:8090", "http://dachstud.example.org:8090", "http://dachstud:9000",
                    "https://dachstud:8090", "http://foreign.invalid:8090"):
        for header in ({"Origin": foreign}, {"Referer": foreign + "/viewer"}):
            assert client.get("/ssddr/", environ_overrides=peer, headers={
                "Host": "dachstud:8090", **header}).status_code == 403


@pytest.mark.parametrize("wildcard", [True, False])
def test_lan_boundary(pilot, tmp_path, monkeypatch, wildcard):
    monkeypatch.setattr("psutil.net_if_addrs", lambda: {
        "lo": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1")],
        "test": [SimpleNamespace(family=socket.AF_INET, address="192.0.2.10")],
    })
    listener = Listener.configure("0.0.0.0" if wildcard else "192.0.2.10", 8090, True,
                                  "192.0.2.0/24,198.51.100.0/24")
    assert listener.probe_address() == "192.0.2.10"
    app = create_app(config={
        **pilot, "INTEGRATED": True, "INTEGRATED_LISTENER": listener, "TRUSTED_HOSTS": listener.hosts,
        "SSDDR_CALIBRATION_REFRESH": False, "SSDDR_WORKSPACE_DIR": tmp_path / "work",
    })
    client = app.test_client()
    origin = "http://192.0.2.10:8090"
    allowed = {"REMOTE_ADDR": "192.0.2.22"}
    for path in ("/", "/archive", "/viewer", "/ssddr/", "/ssddr/static/review.js"):
        response = client.get(path, base_url=origin, environ_overrides=allowed, headers={
            "Origin": origin, "Referer": origin + "/", "X-Forwarded-For": "203.0.113.1"})
        assert response.status_code == 200 and "Access-Control-Allow-Origin" not in response.headers
        assert response.headers["Content-Security-Policy"] == "frame-ancestors 'self'"
        for host in ("untrusted.example:8090", "0.0.0.0:8090", "192.0.2.10:8091"):
            assert client.get(path, base_url=origin, headers={"Host": host}, environ_overrides=allowed).status_code == 400
        assert client.get(path, base_url=origin, environ_overrides={"REMOTE_ADDR": "203.0.113.1"}, headers={
            "X-Forwarded-For": "192.0.2.22", "Forwarded": "for=192.0.2.22"}).status_code == 403
    for path in ("/archive/open", "/close_dataset", "/load_fits_file", "/ssddr/review", "/ssddr/review/viewer"):
        for bad in ({"Origin": "null"}, {"Origin": "http://192.0.2.10:9000"},
                    {"Referer": "https://other.invalid/foo"}, {"Sec-Fetch-Site": "cross-site"}):
            assert client.post(path, base_url=origin, environ_overrides=allowed, headers=bad).status_code == 403
    with client.session_transaction(base_url=origin) as session:
        csrf = session["csrf"]
    first, _, hidden = entries(pilot)
    options = dict(base_url=origin, environ_overrides=allowed, headers={"Origin": origin})
    form = {"revision": "", "dataset_id": first["dataset_id"]}
    assert client.post("/archive/open", data=form, **options).status_code == 403
    form["csrf"] = csrf
    assert client.post("/archive/open", data={**form, "dataset_id": hidden["dataset_id"]}, **options).status_code == 404
    assert client.post("/archive/open", data=form, **options).status_code == 200
    assert client.post("/ssddr/review", **options).status_code == 403
    assert 'data-dataset-url="/api/' in client.get("/viewer", **options).text
    assert 'data-dataset-url=""' in app.test_client().get("/viewer", **options).text
    assert client.get("/archive/refresh", **options).status_code == 404


def test_private_rotation_and_exceptions(tmp_path, monkeypatch):
    log = tmp_path / "rt4fv.log"
    monkeypatch.setattr(operations, "MAX_LOG_BYTES", 200)
    # Isolate application logging from pytest's root handlers.
    logger = logging.Logger("probe")
    monkeypatch.setattr(logging, "basicConfig", lambda handlers, **kwargs: logger.addHandler(handlers[0]))
    monkeypatch.setattr(operations, "events", logging.Logger("rt4.pilot"))
    operations.configure_log(log)
    for i in range(60):
        logger.warning("Cookie secret-token /upload/original.fits")
    try:
        raise ValueError("private-science-sample")
    except ValueError:
        logger.exception("Authorization marker")
    logger.warning("another-private-value")
    logger.handlers[0].close()
    files = list(tmp_path.glob("rt4fv.log*"))
    assert len(files) == 5
    contents = "".join(path.read_text() for path in files)
    assert "ValueError" in contents and "Server diagnostic" in log.read_text()
    assert all(value not in contents for value in (
        "secret-token", "original.fits", "private-science-sample", "another-private-value", "Authorization"))


@pytest.fixture
def settings_files(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in manager.DEFAULTS:
        monkeypatch.delenv(key, raising=False)
    legacy = tmp_path / ".config/rt4-pilot/archive.conf"
    legacy.parent.mkdir(parents=True)
    return checkout / "archive.conf", legacy


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o644, 0o664])
def test_readable_configuration(settings_files, mode, monkeypatch):
    local, legacy = settings_files
    legacy.write_text("RT4_ARCHIVE_PORT=8080\n")
    legacy.chmod(mode)
    # Simulate another operator reading an administrator's file.
    monkeypatch.setattr(os, "getuid", lambda: legacy.stat().st_uid + 1)
    assert manager.configuration()["RT4_ARCHIVE_PORT"] == "8080"
    local.hardlink_to(legacy)
    assert manager.configuration()["RT4_ARCHIVE_PORT"] == "8080"
    assert local.stat().st_mode & 0o777 == mode and local.stat().st_nlink == 2
    local.unlink()
    local.symlink_to(legacy)
    assert manager.configuration()["RT4_ARCHIVE_PORT"] == "8080"
    assert local.is_symlink() and legacy.stat().st_mode & 0o777 == mode


def test_configuration_sources(settings_files, tmp_path, monkeypatch, capsys):
    local, legacy = settings_files
    assert manager.configuration()["RT4_ARCHIVE_ROOT"] is None
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(tmp_path))
    assert manager.configuration()["RT4_ARCHIVE_ROOT"] == str(tmp_path)
    output = capsys.readouterr().out
    assert "no configuration file" in output and "Environment overrides: RT4_ARCHIVE_ROOT" in output
    monkeypatch.delenv("RT4_ARCHIVE_ROOT")
    legacy.write_text("RT4_ARCHIVE_ROOT=/old\nRT4_ARCHIVE_ALLOW_NETWORK=1\nRT4_ARCHIVE_HOST=0.0.0.0\n")
    assert manager.configuration()["RT4_ARCHIVE_ROOT"] == "/old"
    assert str(legacy) in capsys.readouterr().out
    local.write_text("RT4_ARCHIVE_PORT=8080\n")
    assert manager.configuration() == dict(manager.DEFAULTS, RT4_ARCHIVE_PORT="8080")
    assert str(local) in capsys.readouterr().out
    legacy.write_text("not a setting\n")
    local.write_text("RT4_ARCHIVE_ROOT=/new\nRT4_ARCHIVE_PORT=8080\n")
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(tmp_path))
    assert manager.configuration() == dict(manager.DEFAULTS, RT4_ARCHIVE_ROOT=str(tmp_path), RT4_ARCHIVE_PORT="8080")


def test_local_lan_settings_and_restart_conflict(settings_files, monkeypatch):
    local, _ = settings_files
    local.write_text("RT4_ARCHIVE_HOST=0.0.0.0\nRT4_ARCHIVE_ALLOW_NETWORK=1\n"
                     "RT4_ARCHIVE_ALLOWED_CIDRS=127.0.0.1/32,192.0.2.0/24\n"
                     "RT4_ARCHIVE_ALLOWED_HOSTS=archive.example.org\n")
    listener = manager.listener_for(manager.configuration())
    assert listener.probe_address() == "127.0.0.1"
    assert listener.allowed_hosts == ("archive.example.org",)
    assert list(map(str, listener.networks)) == ["127.0.0.1/32", "192.0.2.0/24"]
    previous = {"host": "127.0.0.1", "port": 8090}
    sockets = [SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=8090))]
    monkeypatch.setattr(manager.psutil, "net_connections", lambda kind: sockets)
    manager.check_port(listener, previous)
    sockets.append(SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="192.0.2.1", port=8090)))
    with pytest.raises(ValueError, match="Cannot bind"):
        manager.check_port(listener, previous)


def test_invalid_local_configuration_never_falls_back(settings_files, tmp_path, monkeypatch):
    local, legacy = settings_files
    legacy.write_text("RT4_ARCHIVE_ROOT=/old\n")
    local.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="Broken.*archive.conf"):
        manager.configuration()
    local.unlink()
    local.mkdir()
    with pytest.raises(ValueError, match="regular configuration"):
        manager.configuration()
    local.rmdir()
    os.mkfifo(local)
    with pytest.raises(ValueError, match="regular configuration"):
        manager.configuration()
    local.unlink()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(local.name)
        with pytest.raises(ValueError, match="regular configuration"):
            manager.configuration()
    local.unlink()
    for invalid in ("UNKNOWN=1", "RT4_ARCHIVE_PORT=", "echo unsafe",
                    "RT4_ARCHIVE_ROOT=$(touch unsafe)", "RT4_ARCHIVE_STATE=`touch unsafe`"):
        local.write_text("# comment\n" + invalid)
        with pytest.raises(ValueError, match="Invalid RT4 setting on line 2"):
            manager.configuration()
    assert not (local.parent / "unsafe").exists()
    local.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="Cannot read configuration"):
        manager.configuration()
    local.write_text("RT4_ARCHIVE_ROOT=/new\n")
    local.chmod(0)
    if os.access(local, os.R_OK):
        def denied(*args, **kwargs):
            raise PermissionError("Permission denied")
        monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(ValueError, match="Cannot read configuration.*archive.conf"):
        manager.configuration()


def test_configuration_precedence_and_state(settings_files, tmp_path, monkeypatch):
    config, _ = settings_files
    config.write_text("RT4_ARCHIVE_PORT=8080\n")
    config.chmod(0o644)
    assert manager.configuration()["RT4_ARCHIVE_PORT"] == "8080"
    monkeypatch.setenv("RT4_ARCHIVE_PORT", "8090")
    assert manager.configuration()["RT4_ARCHIVE_PORT"] == "8090"
    monkeypatch.delenv("RT4_ARCHIVE_ALLOWED_HOSTS", raising=False)
    config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=pilot\t\n")
    with pytest.raises(ValueError, match="allowed-hosts"):
        manager.listener_for(manager.configuration())
    config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=pilot, Pilot.Example.org \n")
    assert manager.listener_for(manager.configuration()).allowed_hosts == ("pilot", "pilot.example.org")
    monkeypatch.setenv("RT4_ARCHIVE_ALLOWED_HOSTS", "override")
    assert manager.listener_for(manager.configuration()).allowed_hosts == ("override",)
    monkeypatch.setenv("RT4_ARCHIVE_ALLOW_NETWORK", "yes")
    with pytest.raises(ValueError, match="0 or 1"):
        manager.listener_for(manager.configuration())
    config.write_text("echo unsafe\n")
    with pytest.raises(ValueError, match="Invalid RT4"):
        manager.configuration()
    root = tmp_path / "fits"
    with pytest.raises(ValueError, match="outside"):
        manager.state_directory(root / "state", root)
    assert not root.exists()
    state = manager.state_directory(tmp_path / "state", root)
    (state / "rt4fv.log").symlink_to(config)
    with pytest.raises(ValueError, match="0600"):
        manager.state_directory(state, root)


@pytest.mark.parametrize("name", ["rt4fv.pid", "server.lock", "operation.lock", "index.zip", "index.zip.flags-pending", "refresh.json", "index.zip.refresh.lock", "rt4fv.log", "refresh.log"])
def test_runtime_files_still_private(tmp_path, name, monkeypatch):
    root = tmp_path / "archive"
    state = manager.state_directory(tmp_path / "state", root)
    target = state / name
    target.touch()
    target.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        manager.state_directory(state, root)
    target.chmod(0o600)
    link = tmp_path / "extra"
    link.hardlink_to(target)
    with pytest.raises(ValueError, match="0600"):
        manager.state_directory(state, root)
    link.unlink()
    manager.state_directory(state, root)
    monkeypatch.setattr(os, "getuid", lambda: target.stat().st_uid + 1)
    with pytest.raises(ValueError, match="operator-owned"):
        manager.private_file(target)


def test_portable_example_and_gitignore(settings_files):
    local, _ = settings_files
    example = SCRIPT.parent / "configs/archive.conf.example"
    shutil.copyfile(example, local)
    assert manager.configuration() == dict(manager.DEFAULTS, RT4_ARCHIVE_ROOT="/path/to/fits_sources")
    for path in (example, SCRIPT, Path(manager.__file__)):
        assert "/home/" not in path.read_text()
    assert subprocess.run(["git", "check-ignore", "-q", "archive.conf"], cwd=SCRIPT.parent).returncode == 0
    assert subprocess.run(["git", "check-ignore", "-q", example.name], cwd=SCRIPT.parent).returncode == 1


def test_wrong_http_service_is_not_ready(monkeypatch):
    class Response:
        status = 200

        def read(self, size):
            return b"<html>Unrelated HTTP service</html>"

    monkeypatch.setattr(manager.HTTPConnection, "request", lambda *args: None)
    monkeypatch.setattr(manager.HTTPConnection, "getresponse", lambda self: Response())
    assert not manager.ready(dict(probe="127.0.0.1", port=8081))


SCRIPT = Path(__file__).resolve().parents[1] / "start_archive.sh"


def test_missing_environment(tmp_path):
    script = shutil.copy(SCRIPT, tmp_path)
    result = subprocess.run([script], capture_output=True, text=True)
    assert result.returncode and "uv sync --locked --python 3.13" in result.stderr


@pytest.mark.parametrize("command", [("rt4-online",), ("python", "-m", "rt4_online")])
def test_integrated_entry_points(command, launcher, settings_files, tmp_path):
    checkout = settings_files[0].parent
    config = checkout / "configs"
    config.mkdir()
    # A wheel can use a local operator file and its own packaged registry.
    root = tmp_path / "input"
    root.mkdir()
    state = tmp_path / "pilot"
    (config / "archive.conf").write_text(f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\n")
    tool, *args = command
    result = subprocess.run([Path(sys.prefix) / "bin" / tool, *args, "update-astronomy"], cwd=checkout,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and "IERS A missing" in result.stdout
    assert str(tmp_path / "astronomy") in result.stdout and "[DOWNLOAD]" not in result.stdout
    assert not (state / "index.zip").exists()
    result = subprocess.run([Path(sys.prefix) / "bin" / tool, *args, "refresh"], cwd=checkout,
                            capture_output=True, text=True, timeout=40, check=True)
    assert str(config / "archive.conf") in result.stdout
    assert '"scanned": 0' in result.stdout and (state / "index.zip").exists()
    assert not (state / "rt4fv.pid").exists()


@pytest.fixture
def launcher(tmp_path, monkeypatch, settings_files):
    if sys.version_info[:2] != (3, 13) or not sys.platform.startswith("linux"):
        pytest.skip("Managed deployment requires Linux and Python 3.13")
    checkout = settings_files[0].parent
    script = tmp_path / "start"
    script.symlink_to(shutil.copy(SCRIPT, checkout))
    (checkout / ".venv").symlink_to(sys.prefix)
    tools = tmp_path / "tools"
    tools.mkdir()
    for executable in ("bash", "readlink", "dirname", "git", "tail"):
        (tools / executable).symlink_to(shutil.which(executable))
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "runtime"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    astro = tmp_path / "astronomy"
    astro.mkdir()
    monkeypatch.setenv("ASTROPY_CACHE_DIR", str(astro))
    monkeypatch.setenv("ASTROPY_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")

    def run(*args, ok=True):
        result = subprocess.run([script, *args], cwd=tmp_path, capture_output=True, text=True, timeout=40)
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result.stdout + result.stderr

    return run


def test_missing_root_and_environment_only(launcher, settings_files, tmp_path, monkeypatch):
    local, legacy = settings_files
    for action in ("start", "restart", "refresh"):
        error = launcher(action, ok=False)
        assert "Archive root is not configured" in error and "cp configs/archive.conf.example configs/archive.conf" in error
        assert "RT4_ARCHIVE_ROOT" in error
    assert "IERS A missing" in launcher("check-astronomy", ok=False)
    root = tmp_path / "input"
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(root))
    assert "readable" in launcher("refresh", ok=False)
    assert not root.exists()
    root.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(root)
    with pytest.raises(ValueError, match="symlinks"):
        manager.require_root(alias)
    with monkeypatch.context() as patch:
        patch.setattr(os, "access", lambda *args: False)
        with pytest.raises(ValueError, match="readable"):
            manager.require_root(root)
    output = launcher("refresh")
    assert "Environment overrides: RT4_ARCHIVE_ROOT" in output and '"scanned": 0' in output
    assert not local.exists() and not legacy.exists()


def test_managed_root_only(launcher, settings_files, tmp_path):
    local, legacy = settings_files
    # This check intentionally exercises the actual default port. Never
    # contact a service already using it on a developer's machine.
    try:
        manager.check_port(manager.listener_for(manager.DEFAULTS))
    except ValueError as exc:
        if exc.__cause__.errno == errno.EADDRINUSE:
            pytest.skip("Loopback port 8090 is already occupied")
        raise
    root = tmp_path / "FITS archive"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    shutil.copyfile(SAMPLES[0], band / "a.fits")
    state = tmp_path / ".local/state/rt4-pilot"
    (tmp_path / "archive.conf").write_text("wrong working directory\n")
    legacy.write_text("RT4_ARCHIVE_HOST=0.0.0.0\n")
    local.write_text(f"RT4_ARCHIVE_ROOT={root}\n")
    local.chmod(0o664)
    original = local.read_bytes()
    try:
        output = launcher()
        assert str(local) in output and "Archive ready on 127.0.0.1 port 8090" in output
        assert '"scanned": 1' in output and (state / "index.zip").exists()
        assert local.read_bytes() == original and local.stat().st_mode & 0o777 == 0o664
        record = manager.running(state)
        assert record and record["root"] == str(root)
        local.write_text("# Root setting removed\n")
        assert "Archive root is not configured" in launcher("restart", ok=False)
        assert "Archive ready" in launcher("status")
        assert manager.running(state) == record
        root.rename(tmp_path / "offline")
        local.write_bytes(original)
        assert "readable" in launcher("restart", ok=False)
        assert manager.running(state) == record
        assert "Pilot stopped" in launcher("stop")
    finally:
        if record := manager.running(state):
            manager.stop(state, record)


def test_managed_lifecycle(tmp_path, monkeypatch, launcher, settings_files):
    run = launcher
    local, config = settings_files
    root = tmp_path / "input"
    state = tmp_path / "state"
    astro = tmp_path / "astronomy"
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(root))
    monkeypatch.setenv("RT4_ARCHIVE_STATE", str(state))
    assert "IERS A missing" in run("check-astronomy", ok=False)
    assert not state.exists() and not list(astro.iterdir())
    help_text = run("--help")
    assert "update-astronomy" in help_text and "update-leap-seconds" in help_text
    missing = run("update-leap-seconds", ok=False)
    assert "IERS A missing" in missing and "setup-astronomy" in missing and "[DOWNLOAD]" not in missing
    assert "IERS A missing" in run("update-astronomy", ok=False)
    assert "IERS A download failed" in run("setup-astronomy", ok=False)
    assert "IERS A download failed" in (state / "refresh.log").read_text()
    assert not (state / "rt4fv.pid").exists() and not (state / "index.zip").exists()
    assert "readable" in run(ok=False)
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    shutil.copyfile(SAMPLES[0], band / "a.fits")
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        monkeypatch.setenv("RT4_ARCHIVE_PORT", str(busy.getsockname()[1]))
        assert "Cannot bind" in run(ok=False)
        assert not (state / "index.zip").exists()
        assert busy.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
    pidfile = state / "rt4fv.pid"
    pidfile.write_text(json.dumps({"pid": os.getpid(), "birth": -1}))
    pidfile.chmod(0o600)
    assert "No signal sent" in run("stop", ok=False)
    with manager.lock(state / "operation.lock"):
        assert "busy" in run("start", ok=False)
        assert "busy" in run("update-astronomy", ok=False)
        assert "busy" in run("update-leap-seconds", ok=False)
    monkeypatch.setenv("RT4_ARCHIVE_ALLOW_FLAG_WRITES", "1")
    try:
        initial_start = run()
        argv = manager.running(state)["argv"]
        assert "--allow-flag-writes" in argv and "--flag-write-cidrs" not in argv
        assert '"scanned": 1' in initial_start and "SSDDR astronomy unavailable" in initial_start
        status = run("status")
        assert "Archive ready" in status and "SSDDR scientific operations unavailable" in status
        assert "[DOWNLOAD]" not in status
        initial = pidfile.read_bytes()
        assert "already running" in run("start", ok=False)
        assert '"reused": 1' in run("refresh")
        assert pidfile.read_bytes() == initial
        url = f"http://127.0.0.1:{os.environ['RT4_ARCHIVE_PORT']}"
        http = build_opener(ProxyHandler({}))
        session = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

        def csrf():
            with session.open(url + "/archive", timeout=5) as response:
                return response.read().split(b'data-csrf="', 1)[1].split(b'"', 1)[0]

        token = csrf()
        protected = (pidfile, state / "index.zip", band / "a.fits")
        before_update = [(path.stat().st_mtime_ns, path.read_bytes()) for path in protected]
        with monkeypatch.context() as patch:
            patch.setenv("ASTROPY_CACHE_DIR", str(tmp_path / "wrong-cache"))
            patch.setenv("RT4_ARCHIVE_ROOT", str(tmp_path / "wrong-root"))
            result = run("update-astronomy", ok=False)
        assert str(astro) in result and "IERS A missing" in result and "[DOWNLOAD]" not in result
        assert token and csrf() == token
        assert before_update == [(path.stat().st_mtime_ns, path.read_bytes()) for path in protected]
        named = Request(url, headers={"Host": f"DaChStUd:{os.environ['RT4_ARCHIVE_PORT']}"})
        with pytest.raises(HTTPError) as failure:
            http.open(named, timeout=5)
        assert failure.value.code == 400
        failure.value.close()
        local.write_text("invalid setting\n")
        assert "Invalid RT4 setting" in run("restart", ok=False)
        local.unlink()
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            with monkeypatch.context() as patch:
                patch.setenv("RT4_ARCHIVE_PORT", str(busy.getsockname()[1]))
                assert "Cannot bind" in run("restart", ok=False)
                patch.setenv("RT4_ARCHIVE_PORT", "65536")
                assert "65535" in run("restart", ok=False)
        with monkeypatch.context() as patch:
            patch.setenv("RT4_ARCHIVE_ROOT", str(band))
            assert "another FITS root" in run("restart", ok=False)
        config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=*\n")
        config.chmod(0o644)
        assert "allowed-hosts" in run("restart", ok=False)
        assert pidfile.read_bytes() == initial
        assert "Archive ready" in run("status")
        config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=dachstud\nRT4_ARCHIVE_FLAG_WRITE_CIDRS=127.0.0.1/32\n")
        restarted = run("restart")
        argv = manager.running(state)["argv"]
        assert "--allow-flag-writes" in argv and argv[argv.index("--flag-write-cidrs") + 1] == "127.0.0.1/32"
        assert str(config) in restarted and "Archive ready" in restarted
        assert pidfile.read_bytes() != initial
        with http.open(named, timeout=5) as response:
            assert response.status == 200 and b'id="applications"' in response.read()
        suffix = Request(url, headers={"Host": f"dachstud.example.invalid:{os.environ['RT4_ARCHIVE_PORT']}"})
        with pytest.raises(HTTPError) as failure:
            http.open(suffix, timeout=5)
        assert failure.value.code == 400
        failure.value.close()
        for file in ("index.zip", "rt4fv.log", "refresh.log", "rt4fv.pid"):
            assert (state / file).stat().st_mode & 0o777 == 0o600
        log = state / "rt4fv.log"
        assert log.read_text().count("Pilot startup") == 2
        # Cross the real rotation threshold with an already-running handler.
        with log.open("ab") as stream:
            stream.truncate(operations.MAX_LOG_BYTES)
        for path in ("/archive/open", "/ssddr/review/viewer", "/ssddr/review/private-test-id/viewer"):
            request = Request(url + path, data=b"csrf=private-test-value",
                              headers={"Cookie": "example=private-test-cookie", "Authorization": "private-test-auth"})
            with pytest.raises(HTTPError) as failure:
                http.open(request, timeout=5)
            assert failure.value.code == 403
            failure.value.close()
        assert (state / "rt4fv.log.1").exists()
        assert "handoff_single" in log.read_text()
        contents = (state / "rt4fv.log.1").read_text() + log.read_text()
        assert "main.open_archive" in contents and "handoff_bulk" in contents
        assert "private-test" not in contents
    finally:
        if manager.running(state):
            run("stop")
    assert not pidfile.exists()
    assert "No managed pilot" in run("status", ok=False)

    before = (state / "index.zip").read_bytes()
    monkeypatch.setattr(manager, "configure_log", lambda path: None)
    def failed_scan(*args):
        raise OSError("scan failed")

    monkeypatch.setattr(manager, "refresh_locked", failed_scan)
    with pytest.raises(ValueError, match="refresh failed"):
        manager.start(manager.configuration(), root, state)
    assert not pidfile.exists() and (state / "index.zip").read_bytes() == before

    monkeypatch.setattr(manager, "update", lambda *args: None)
    monkeypatch.setattr(manager, "READY_TIMEOUT", 2)
    monkeypatch.setattr(manager, "ready", lambda record: False)
    with pytest.raises(ValueError, match="failed readiness"):
        manager.start(manager.configuration(), root, state)
    assert not pidfile.exists()
    manager.check_port(manager.listener_for(manager.configuration()))


def test_flag_write_settings(settings_files, monkeypatch):
    local, _ = settings_files
    defaults = manager.configuration()
    assert defaults["RT4_ARCHIVE_ALLOW_FLAG_WRITES"] == "0"
    local.write_text("RT4_ARCHIVE_ALLOW_FLAG_WRITES=1\n")
    enabled = manager.configuration()
    assert enabled["RT4_ARCHIVE_FLAG_WRITE_CIDRS"] is None
    assert manager.listener_for(enabled) == manager.listener_for(defaults)
    monkeypatch.setenv("RT4_ARCHIVE_FLAG_WRITE_CIDRS", "127.0.0.1/32, ::1/128")
    assert manager.listener_for(manager.configuration()) == manager.listener_for(defaults)
    monkeypatch.setenv("RT4_ARCHIVE_FLAG_WRITE_CIDRS", "")
    with pytest.raises(ValueError, match="Empty"):
        manager.configuration()
    monkeypatch.delenv("RT4_ARCHIVE_FLAG_WRITE_CIDRS")
    local.write_text("RT4_ARCHIVE_FLAG_WRITE_CIDRS=\n")
    with pytest.raises(ValueError, match="Invalid RT4 setting"):
        manager.configuration()
    local.write_text("RT4_ARCHIVE_ALLOW_FLAG_WRITES=1\nRT4_ARCHIVE_FLAG_WRITE_CIDRS=0.0.0.0/0\n")
    with pytest.raises(ValueError, match="CIDR"):
        manager.listener_for(manager.configuration())
    monkeypatch.setenv("RT4_ARCHIVE_ALLOW_FLAG_WRITES", "yes")
    with pytest.raises(ValueError, match="0 or 1"):
        manager.listener_for(manager.configuration())


def test_pinned_flag_writes_rejected(pilot):
    with pytest.raises(ValueError, match="integrated live"):
        create_app(config={**pilot, "INTEGRATED": True, "ARCHIVE_ALLOW_FLAG_WRITES": True})


def test_refresh_interval(settings_files, monkeypatch):
    local, _ = settings_files
    key = "RT4_ARCHIVE_REFRESH_INTERVAL"
    assert manager.configuration()[key] == "3600"
    local.write_text(f"{key}=15\n")
    assert manager.configuration()[key] == "15"
    monkeypatch.setenv(key, "0")
    assert manager.configuration()[key] == "0"
    for value in ("", "-1", "3.5", "1h", "+2", "abc", " 3"):
        monkeypatch.setenv(key, value)
        with pytest.raises(ValueError, match=key):
            manager.configuration()


def test_refresh_schedule(monkeypatch, tmp_path):
    timer = manager.pilot_refresh
    clock = [100.0]
    calls = []
    data = {"anchor": 100.0, "pid": os.getpid()}
    monkeypatch.setattr(timer, "monotonic", lambda: clock[0])
    monkeypatch.setattr(timer, "read_status", lambda state: data)

    class Stop:
        def is_set(self):
            return len(calls) == 2

        def wait(self, seconds):
            if clock[0] == 100:
                data["anchor"] = 200.0  # manual success during the first sleep
            clock[0] += seconds

    def worker(*args):
        calls.append(clock[0])
        clock[0] += 8000  # skip missed intervals
        data["anchor"] = clock[0]

    monkeypatch.setattr(timer, "run_worker", worker)
    timer.schedule(Stop(), tmp_path, tmp_path, 3600)
    assert calls == [3800, 15400]
    monkeypatch.setattr(timer, "Thread", lambda **kw: pytest.fail("disabled scheduler"))
    with timer.scheduler(tmp_path, tmp_path, 0):
        pass


def test_managed_automatic_refresh(launcher, settings_files, tmp_path):
    local, _ = settings_files
    root, state = tmp_path / "fits", tmp_path / "state"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    shutil.copyfile(SAMPLES[0], band / "a.fits")
    log = state / "refresh.log"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\nRT4_ARCHIVE_PORT={port}\n"
    local.write_text(config + "RT4_ARCHIVE_REFRESH_INTERVAL=2\n")

    def wait_for(message):
        end = monotonic() + 15
        while monotonic() < end:
            if message in log.read_text():
                return
            sleep(0.05)
        pytest.fail(log.read_text()[-2000:])

    try:
        launcher()
        running = manager.running(state)
        assert running["interval"] == 2 and "trigger=automatic" not in log.read_text()
        assert '"published": false' in launcher("refresh")
        assert manager.pilot_refresh.read_status(state)["trigger"] == "manual"
        before = (state / "index.zip").read_bytes()
        offline = root.rename(tmp_path / "offline")
        wait_for("Refresh failed trigger=automatic")
        assert (state / "index.zip").read_bytes() == before
        offline.rename(root)
        new = root / "25.1+3.4/m_band/night"
        new.mkdir(parents=True)
        amended(new, name="new.fits", OBJECT="New")
        wait_for("Refresh complete trigger=automatic")
        assert '"datasets": 2' in log.read_text() and manager.running(state) == running
        status = launcher("status")
        assert "enabled (2s)" in status and "Last refresh failure" in status
        assert "Last successful refresh: 20" in status and "Next:" in status
        assert "Archive ready" in launcher("restart")
        restarted = manager.running(state)
        assert restarted["pid"] != running["pid"]
        assert not manager.psutil.pid_exists(running["pid"])
        assert manager.pilot_refresh.read_status(state)["pid"] == restarted["pid"]
        assert "trigger=automatic" not in log.read_text().rsplit("Refresh complete trigger=startup", 1)[1]

        # Stop in a real scan that could otherwise outlive the serving process.
        for i in range(1500):
            (band / f"copy-{i}.fits").hardlink_to(band / "a.fits")
        end = monotonic() + 12
        while monotonic() < end:
            if list(state.glob(".refresh-*/observation.fits")):
                break
            sleep(0.02)
        else:
            pytest.fail("No in-flight refresh")
        worker = int(log.read_text().split("Refresh started trigger=automatic")[-1].split("pid=")[1].split()[0])
        assert "Pilot stopped" in launcher("stop")
        assert not manager.psutil.pid_exists(worker)
        assert not list(state.glob(".refresh-*"))
        with manager.refresh_lock(state / "index.zip"):
            pass
        for path in band.glob("copy-*"):
            path.unlink()
        local.write_text(config + "RT4_ARCHIVE_REFRESH_INTERVAL=0\n")
        launcher()
        count = log.read_text().count("Refresh started trigger=automatic")
        assert "disabled (0s)" in launcher("status")
        assert manager.running(state)["pid"] != running["pid"]
        assert log.read_text().count("Refresh started trigger=automatic") == count
    finally:
        if record := manager.running(state):
            manager.stop(state, record)


def test_managed_refresh_and_explicit_shadow(launcher, settings_files, tmp_path):
    local, _ = settings_files
    root, state = tmp_path / "fits", tmp_path / "state"
    band = root / "109.871+2.114/m_band"
    band.mkdir(parents=True)
    shutil.copyfile(SAMPLES[0], band / "a.fits")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = f"RT4_ARCHIVE_ROOT={root}\nRT4_ARCHIVE_STATE={state}\nRT4_ARCHIVE_PORT={port}\n"
    local.write_text(config + "RT4_ARCHIVE_REFRESH_INTERVAL=0\n")
    launcher("index", "init")
    launcher("index", "build")
    shutil.copyfile(SAMPLES[1], band / "b.fits")

    def reconcile():
        before = (state / "refresh.json").read_bytes()
        assert '"added": 1' in launcher("index", "refresh")
        assert '"status": "equivalent"' in launcher("index", "compare-reads")
        assert (state / "refresh.json").read_bytes() == before

    try:
        launcher()
        assert "disabled (0s)" in launcher("status")
        reconcile()
        shutil.copyfile(SAMPLES[2], band / "c.fits")
        launcher("refresh")
        reconcile()
        local.write_text(config + "RT4_ARCHIVE_REFRESH_INTERVAL=2\n")
        launcher("restart")
        shutil.copyfile(SAMPLES[3], band / "d.part")
        (band / "d.part").rename(band / "d.fits")
        end = monotonic() + 15
        while "Refresh complete trigger=automatic" not in (state / "refresh.log").read_text():
            if monotonic() > end:
                pytest.fail("No automatic refresh")
            sleep(0.05)
        launcher("stop")
        reconcile()
    finally:
        if record := manager.running(state):
            manager.stop(state, record)


def test_worker_failure_records_retry(tmp_path):
    timer = manager.pilot_refresh
    timer.write_status(tmp_path, {"anchor": 1, "success": "earlier"})
    timer.worker_failure(tmp_path, 1, 0.125)
    status = timer.read_status(tmp_path)
    assert status["success"] == "earlier" and status["duration"] == 0.125
    assert "worker failed" in status["failure"] and status["anchor"] > 1
    assert "Refresh failed trigger=automatic" in (tmp_path / "refresh.log").read_text()
    timer.worker_failure(tmp_path, 1, 2)
    assert timer.read_status(tmp_path) == status


def test_central_configuration_precedes_local_without_merging(settings_files, monkeypatch, capsys):
    local, legacy = settings_files
    local.write_text("RT4_ARCHIVE_ALLOW_NETWORK=1\n")
    legacy.write_text("RT4_ARCHIVE_ALLOW_UPLOADS=1\n")
    config = local.parent / "configs/archive.conf"
    config.parent.mkdir()
    config.write_text("RT4_ARCHIVE_PORT=8100\nRT4_ARCHIVE_ROOT=/test\n")
    config.chmod(0o644)
    monkeypatch.setenv("RT4_ARCHIVE_PORT", "8200")
    assert manager.configuration() == dict(manager.DEFAULTS, RT4_ARCHIVE_PORT="8200", RT4_ARCHIVE_ROOT="/test")
    assert str(config) in capsys.readouterr().out
    config.write_text("INVALID=1\n")
    with pytest.raises(ValueError, match="configs/archive.conf"):
        manager.configuration()
    assert subprocess.run(["git", "check-ignore", "-q", "configs/archive.conf"], cwd=SCRIPT.parent).returncode == 0
