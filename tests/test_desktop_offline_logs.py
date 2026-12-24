"""Isolated loopback lifecycle tests. No desktop or user database required."""

import http.client
import json
import socket
import time

from scripts import serve_offline_logs as app
from scripts.desktop_offline_logs import LocalServer


def test_desktop_service_ready_then_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "PORT", 0)
    service = LocalServer(tmp_path)
    assert not service.ready
    service.start()
    try:
        deadline = time.monotonic() + 10
        while service.is_alive() and not service.ready and time.monotonic() < deadline:
            time.sleep(0.02)
        assert service.ready and not service.error
        port = service.server.servers[0].sockets[0].getsockname()[1]
        client = http.client.HTTPConnection(app.HOST, port, timeout=3)
        try:
            client.request("GET", "/api/health")
            assert json.loads(client.getresponse().read())["status"] == "ok"
            client.request("GET", "/api/offline-logs")
            assert client.getresponse().status == 401
        finally:
            client.close()
        assert (tmp_path / "history.sqlite3").is_file()
        assert service.token != LocalServer(tmp_path).token
    finally:
        service.stop()
        service.join(timeout=10)
    assert not service.is_alive()
    assert not service.ready


def test_busy_port_is_not_adopted(tmp_path, monkeypatch):
    with socket.socket() as existing:
        existing.bind((app.HOST, 0))
        existing.listen()
        port = existing.getsockname()[1]
        monkeypatch.setattr(app, "PORT", port)
        service = LocalServer(tmp_path)
        service.start()
        service.join(timeout=10)
        assert not service.is_alive() and not service.ready
        assert str(port) in service.error
        assert not (tmp_path / "history.sqlite3").exists()
        assert existing.getsockname() == (app.HOST, port)
