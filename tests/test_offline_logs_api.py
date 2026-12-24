import json
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller import offline_logs
from controller.api import AppSettings, create_app
from scripts.serve_offline_logs import HOST, ORIGIN, offline_app

URL = "/api/offline-logs"
ROOT = Path(__file__).resolve().parents[1]
NDJSON = {"Content-Type": "application/x-ndjson"}


def login(client, key):
    response = client.post("/api/session", json={"access_token": key})
    client.headers.update({"X-CSRF-Token": response.json()["csrf_token"]})


def connect(app):
    return TestClient(app, base_url=ORIGIN, client=(HOST, 8031), headers={"origin": ORIGIN})


@pytest.fixture
def client(tmp_path):
    key = secrets.token_hex(16)
    with connect(offline_app(tmp_path, key)) as session:
        login(session, key)
        yield session


def test_login_csrf_origin_and_modes(tmp_path):
    key = secrets.token_hex(16)
    app = offline_app(tmp_path, key)
    with connect(app) as c:
        for path in (URL, URL + "/log_" + "a"*32, URL + "/log_" + "a"*32 + "/alerts/1"):
            assert c.get(path).status_code == 401
        assert c.post(URL, content=b"{}", headers=NDJSON).status_code == 401
        assert c.post(URL + "/samples/normal").status_code == 401
        login(c, key)
        assert c.post(URL, headers={**NDJSON, "X-CSRF-Token": "bad"}).status_code == 403
        assert c.post(URL + "/samples/normal", headers={"Origin": "https://invalid.test"}).status_code == 403
        assert c.post(URL, json={"path": "/etc/passwd"}).status_code == 415
        assert c.post(URL + "/samples/other").status_code == 422
        assert c.get(URL + "/bad_id").status_code == 422
        assert c.get("/api/conversations").status_code == 404
        assert c.get(URL).json()["items"] == []

    for saved in (False, True):
        settings = AppSettings(database_path=tmp_path / "existing.sqlite3", reports_path=tmp_path,
                               access_token=key, session_secret=secrets.token_hex(32),
                               allowed_origins=frozenset({ORIGIN}), saved_results_only=saved)
        with connect(create_app(settings=settings, clients={})) as c:
            login(c, key)
            assert bool(c.get("/api/config").json()["offline_logs"]) == (not saved)
            assert c.post(URL + "/samples/exercise").status_code == (404 if saved else 201)


@pytest.mark.parametrize("name", ["normal", "exercise"])
def test_cli_and_browser_upload_and_sample_agree(name, client, tmp_path):
    source = offline_logs.SAMPLES[name]
    output = tmp_path / "cli.json"
    subprocess.run([sys.executable, "-X", "utf8", "-S", "-m", "offline_detection",
                    "--input", source, "--output", output], cwd=ROOT, check=True)
    cli = json.loads(output.read_bytes())
    for response in (client.post(URL + "/samples/" + name),
                     client.post(URL, content=source.read_bytes(), headers=NDJSON)):
        assert response.status_code == 201
        analysis = response.json()
        assert analysis["summary"] == cli["summary"]
        assert analysis["status"] == "completed"
        base = URL + "/" + analysis["analysis_id"]
        for section in ("alerts", "deferred"):
            listing = client.get(base, params={"section": section})
            assert listing.headers["Cache-Control"] == "no-store"
            assert "event_ids" not in listing.text
            rows = listing.json()["findings"]
            assert len(rows) == len(cli[section])
            for i, (item, expected) in enumerate(zip(rows, cli[section], strict=True), 1):
                result = client.get(f"{base}/{section}/{i}").json()
                assert item["rule_id"] == result["rule_id"] == expected["rule_id"]
                assert result["event_ids"] == expected["event_ids"]
                assert result["evidence_count"] == len(expected["event_ids"])
                assert (result["start"], result["end"]) == (expected["start"], expected["end"])
                assert all(result[k] for k in ("subject", "values", "limits", "reason"))
    assert len(client.get(URL).json()["items"]) == 2


def test_mixed_and_all_invalid_no_input_echo(client, caplog):
    bad = b'{"raw":"PRIVATE-MARKER"\n'
    normal = offline_logs.SAMPLES["normal"].read_bytes()
    for data, accepted, status in [(bad + normal, 8, "completed"), (bad, 0, "invalid"), (b"", 0, "invalid")]:
        result = client.post(URL, content=data, headers=NDJSON)
        row = result.json()
        assert row["summary"]["accepted"] == accepted and row["status"] == status
        assert row["summary"]["excluded"] == int(bool(data))
        if data:
            assert row["errors"][0]["line"] == 1
        assert "PRIVATE-MARKER" not in result.text
    assert "PRIVATE-MARKER" not in caplog.text + client.get(URL).text


def test_streaming_limit_with_and_without_length(client, monkeypatch):
    monkeypatch.setattr(offline_logs, "MAX_BYTES", 9)
    assert client.post(URL, content=b"a"*10, headers=NDJSON).status_code == 413
    for extra in ({}, {"content-length": "1"}):
        response = client.post(URL, content=iter([b"12345", b"12345"]), headers={**NDJSON, **extra})
        assert response.status_code == 413
    assert client.get(URL).json()["items"] == []
    assert client.post(URL, content=b"a"*9, headers=NDJSON).status_code == 201


def test_pages_and_restart_same_evidence(tmp_path):
    token = secrets.token_hex(16)
    line = json.loads(offline_logs.SAMPLES["exercise"].read_bytes().splitlines()[0])
    ports = [1, 2] + [1] * 2047 + [3]
    data = b"".join(json.dumps(dict(line, id=f"ev-{i:04}", dst_port=port)).encode() + b"\n"
                    for i, port in enumerate(ports))
    with connect(offline_app(tmp_path, token)) as c:
        login(c, token)
        created = c.post(URL, content=data, headers=NDJSON).json()
        path = URL + "/" + created["analysis_id"] + "/alerts/1"
        first = c.get(path).json()
        assert first["evidence_count"] == 2050
        assert first["event_ids"] == [f"ev-{i:04}" for i in range(20)]
        assert "ev-0020" not in json.dumps(first)
    with connect(offline_app(tmp_path, token)) as c:
        login(c, token)
        assert c.get(path).json() == first
        assert c.get(path + "?page=103").json()["event_ids"][-1] == "ev-2049"
        assert c.get(path + "?page=104").status_code == 404
        assert c.get(path + "?page=0").status_code == 422
        assert c.get(URL).json()["items"] == [created]
        repo = c.app.state.repository
        assert repo.log_history("other", 0, 20) == []
        assert repo.log_finding("other", created["analysis_id"], "alerts", 1, 1) is None


def test_finding_pages_do_not_embed_evidence(client):
    line = json.loads(offline_logs.SAMPLES["exercise"].read_bytes().splitlines()[1])
    data = b"".join(json.dumps(dict(line, id=f"row-{i}", device=f"d{i}")).encode() + b"\n"
                    for i in range(21))
    analysis = client.post(URL, content=data, headers=NDJSON).json()
    path = URL + "/" + analysis["analysis_id"] + "?section=deferred"
    assert len(client.get(path).json()["findings"]) == 20
    last = client.get(path + "&page=2").json()["findings"]
    assert len(last) == 1 and last[0]["number"] == 21 and "event_ids" not in last[0]


def test_failure_after_one_finding_rolls_back(client, monkeypatch):
    real = offline_logs.findings

    def broken(report):
        yield next(real(report))
        raise RuntimeError("sensitive input")

    monkeypatch.setattr(offline_logs, "findings", broken)
    response = client.post(URL + "/samples/exercise")
    assert response.status_code == 500 and "sensitive" not in response.text
    assert client.get(URL).json()["items"] == []
    with client.app.state.repository._connect() as db:
        for table in ("log_analyses", "log_findings", "log_evidence_pages"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
