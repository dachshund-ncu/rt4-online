"""Local WSGI and Linux operator checks. No external interface is bound."""

import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import pytest

from rt4_simple_fits_viewer import cli, create_app, operations, pilot as manager
from rt4_simple_fits_viewer.network import Listener
from test_archive import pilot, entries
from test_viewer import SAMPLES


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


def test_configuration_precedence_and_state(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".config/rt4-pilot/archive.conf"
    config.parent.mkdir(parents=True)
    config.write_text("RT4_ARCHIVE_PORT=8080\n")
    config.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        manager.configuration()
    config.chmod(0o600)
    monkeypatch.delenv("RT4_ARCHIVE_PORT", raising=False)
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


@pytest.mark.skipif(sys.version_info[:2] != (3, 13) or not sys.platform.startswith("linux"),
                    reason="Managed deployment requires Linux and Python 3.13")
def test_managed_lifecycle(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    script = shutil.copy(SCRIPT, checkout)
    (checkout / ".venv").symlink_to(sys.prefix)
    tools = tmp_path / "tools"
    tools.mkdir()
    for executable in ("bash", "readlink", "dirname", "git", "tail"):
        (tools / executable).symlink_to(shutil.which(executable))
    root = tmp_path / "input"
    state = tmp_path / "state"
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "runtime"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    astro = tmp_path / "astronomy"
    astro.mkdir()
    monkeypatch.setenv("ASTROPY_CACHE_DIR", str(astro))
    monkeypatch.setenv("ASTROPY_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    for key in manager.DEFAULTS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RT4_ARCHIVE_ROOT", str(root))
    monkeypatch.setenv("RT4_ARCHIVE_STATE", str(state))

    def run(*args, ok=True):
        result = subprocess.run([script, *args], cwd=tmp_path, capture_output=True, text=True, timeout=40)
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result.stdout + result.stderr

    assert "IERS A missing" in run("check-astronomy", ok=False)
    assert not state.exists() and not list(astro.iterdir())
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
    try:
        initial_start = run()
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
        named = Request(url, headers={"Host": f"DaChStUd:{os.environ['RT4_ARCHIVE_PORT']}"})
        with pytest.raises(HTTPError) as failure:
            http.open(named, timeout=5)
        assert failure.value.code == 400
        failure.value.close()
        config = tmp_path / ".config/rt4-pilot/archive.conf"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=*\n")
        config.chmod(0o600)
        assert "allowed-hosts" in run("restart", ok=False)
        assert pidfile.read_bytes() == initial
        config.write_text("RT4_ARCHIVE_ALLOWED_HOSTS=dachstud\n")
        assert "Archive ready" in run("restart")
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

    monkeypatch.setattr(manager, "refresh", failed_scan)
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
