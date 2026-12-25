"""Loopback Waitress regression. Run with pytest tests/http_resource_admission.py."""

from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
from threading import Event, Thread

import pytest
from waitress import create_server

from performance import Client
from rt4_online import datasets, uploads
from test_resources import make_app
from test_viewer import SAMPLES


# The bundled 2,048-row tables need 256 KiB plus 112 bytes per row.
DECODE_BYTES = 256 * 1024 + 2048 * 112


def check_manifest(client, expected):
    body, result = client.request(client.dataset)
    assert result["status"] == 200
    assert [row["filename"] for row in json.loads(body)["observations"]] == [expected.name]


@pytest.mark.parametrize(("budget_kib", "expected_status"), [(32768, 200), (900, 503)])
def test_parallel_http_replacements(monkeypatch, tmp_path, budget_kib, expected_status):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    budget = budget_kib * 1024
    app = make_app(RESOURCE_MEMORY_BUDGET=budget)
    ledger = app.extensions["resources"]
    server = create_server(app, host="127.0.0.1", port=0, threads=4)
    thread = Thread(target=server.run)
    thread.start()
    release = Event()
    try:
        first, second = Client(server.effective_port), Client(server.effective_port)
        for client, path in zip((first, second), SAMPLES):
            client.page(expected=False)
            assert client.upload([path])["status"] == 200
            client.page()
        reader = Client(server.effective_port)
        reader.cookie, reader.dataset = first.cookie, first.dataset

        # Hold the first staged file and its full decode reservation until
        # Waitress has delivered the second response to its own session.
        held = Event()
        properties = datasets.original_properties
        resize = ledger.resize
        temporary_file = uploads.TemporaryFile
        spools, balances = [], []

        def pause_first(path, headers=None):
            if not held.is_set():
                held.set()
                assert release.wait(15)
            return properties(path, headers)

        def observe_resize(ticket, memory, temp):
            resize(ticket, memory, temp)
            with ledger.lock:
                balances.append((sum(t.operation == "load" for t in ledger.active),
                                 sum(t.memory for t in ledger.active)))

        def track_spool(**kwargs):
            file = temporary_file(**kwargs)
            spools.append(file)
            return file

        monkeypatch.setattr(datasets, "original_properties", pause_first)
        monkeypatch.setattr(ledger, "resize", observe_resize)
        monkeypatch.setattr(uploads, "TemporaryFile", track_spool)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(first.upload, [SAMPLES[2]])
            try:
                assert held.wait(10)
                check_manifest(reader, SAMPLES[0])
                response = second.upload([SAMPLES[3]])
                assert response["status"] == expected_status
                assert not pending.done()
                assert len(spools) == 2 and not spools[0].closed and spools[1].closed
                assert len(list(tmp_path.glob("*/spectrum.fits"))) == 1
                if expected_status == 503:
                    error = response["error"]
                    assert error["code"] == "resource_busy"
                    assert error["resources"]["reserved_bytes"] == DECODE_BYTES
                    assert error["resources"]["required_bytes"] == DECODE_BYTES
                    assert error["resources"]["available_bytes"] == budget - DECODE_BYTES
                    check_manifest(second, SAMPLES[1])
            finally:
                release.set()
            assert pending.result(timeout=10)["status"] == 200
        assert not ledger.active and not list(tmp_path.iterdir())
        if expected_status == 503:
            assert second.upload([SAMPLES[3]])["status"] == 200
        for client, path in ((first, SAMPLES[2]), (second, SAMPLES[3])):
            client.page()
            check_manifest(client, path)
        assert all(file.closed for file in spools)
        assert not list(tmp_path.iterdir())
        assert max(total for _, total in balances) <= budget
        peak = max(total for loads, total in balances if loads == 2)
        preflight = 256 * 1024 + 4 * SAMPLES[3].stat().st_size
        assert peak == DECODE_BYTES + (DECODE_BYTES if expected_status == 200 else preflight)
    finally:
        release.set()
        server.task_dispatcher.shutdown()
        server.close()
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert not ledger.active
