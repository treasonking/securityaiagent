"""Desktop opt-in tests. Only synthetic data and an in-memory OpenAI transport."""
import json
import os
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from controller.log_investigation import DesktopModel
from scripts import desktop_openai as profile
from scripts.serve_offline_logs import HOST, ORIGIN, offline_app

MODEL = "gpt-4.1-mini"
ROOT = "/api/offline-logs"


def test_shortcut_uses_current_key_only_for_one_explicit_request(monkeypatch, tmp_path):
    token = secrets.token_hex(16)
    key = "sk-" + secrets.token_hex(28)
    monkeypatch.setenv("OPENAI_API_KEY", "wrong-inherited-value")
    monkeypatch.setenv("OPENAI_MODEL", "wrong-inherited-model")
    monkeypatch.delenv("OPENAI_CUSTOM_HEADERS", raising=False)
    reads = []
    calls = []

    def read():
        reads.append(1)
        return key

    async def intercept(_transport, request):
        calls.append(request.url)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["authorization"] == "Bearer " + key
        body = json.loads(request.content)
        assert body["model"] == MODEL and body["store"] is False and not body["tools"]
        q = json.loads(body["input"][0]["content"])
        assert set(q) == {"question_type", "deferred", "count", "references"}
        assert all(s not in request.content.decode() for s in
                   ("demo-user", "private-marker", key, token, "L1", "L2", "L3", "L4"))
        data = {"focus": "limits", "references": q["references"]}
        return httpx.Response(200, json={
            "id": "resp_test", "object": "response", "created_at": 1, "status": "completed",
            "model": MODEL, "tools": [], "parallel_tool_calls": False, "tool_choice": "none",
            "output": [{"type": "message", "id": "msg_test", "status": "completed",
                        "role": "assistant", "content": [{"type": "output_text", "annotations": [],
                                                         "text": json.dumps(data)}]}],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercept)
    app = offline_app(tmp_path, token, desktop_model=DesktopModel(MODEL, read))
    with TestClient(app, base_url=ORIGIN, client=(HOST, 5100), headers={"origin": ORIGIN}) as c:
        assert c.get("/api/config").status_code == 401
        csrf = c.post("/api/session", json={"access_token": token}).json()["csrf_token"]
        c.headers["X-CSRF-Token"] = csrf
        conf = c.get("/api/config").json()
        assert conf["offline_logs"]["standalone"] and conf["offline_logs"]["desktop_model"] == MODEL
        assert conf["offline_logs"]["investigation_model"]
        assert not conf["providers"]["openai"]["configured"]
        assert key not in json.dumps(conf)
        assert c.get("/api/conversations").status_code == 404
        assert c.get("/api/operator/runs").status_code == 404
        result = c.post(ROOT + "/samples/exercise").raise_for_status().json()
        path = ROOT + "/" + result["analysis_id"] + "/alerts/2"
        local = {"question": "계정 탈취? private-marker"}
        live = {**local, "method": "openai"}
        assert not c.post(path + "/ask", json=local).json()["answer"]["model_called"]
        assert c.post(path + "/ask", json=live, headers={"X-CSRF-Token": "wrong"}).status_code == 403
        assert c.post(path + "/ask", json={**live, "model": "other"}).status_code == 422
        assert c.post(path + "/ask", json={**live, "page": 2}).status_code == 404
        assert not reads and not calls
        record = c.post(path + "/ask", json=live).raise_for_status().json()
        assert record["answer"]["model_called"]
        assert [r["event_id"] for r in record["answer"]["citations"]] == ["L1", "L2", "L3", "L4"]
        note = c.post(path + "/notes", json=record["review"]).raise_for_status().json()
        assert not c.post(path + "/ask", json=local).json()["answer"]["model_called"]
        assert c.get(path + "/notes/" + note["note_id"]).json()["answer"] == record["answer"]
        assert len(calls) == len(reads) == 1
    assert key.encode() not in (tmp_path / "history.sqlite3").read_bytes()

    # A CLI launch or a missing profile never opts in based on inherited settings.
    with TestClient(offline_app(tmp_path, token), base_url=ORIGIN, client=(HOST, 5100),
                    headers={"origin": ORIGIN}) as c:
        c.headers["X-CSRF-Token"] = c.post("/api/session", json={"access_token": token}).json()["csrf_token"]
        assert not c.get("/api/config").json()["offline_logs"]["investigation_model"]
        assert c.post(path + "/ask", json=live).status_code == 403
        assert c.get(path + "/notes/" + note["note_id"]).json()["answer"] == record["answer"]
        assert len(calls) == len(reads) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_windows_profile_roundtrip_read_on_demand_and_rotation(tmp_path, monkeypatch):
    key = "sk-" + secrets.token_hex(24)
    assert profile.load_model(tmp_path) is None
    profile.configure(tmp_path, MODEL, key)
    path = tmp_path / profile.PROFILE
    assert key.encode() not in path.read_bytes()
    with pytest.raises(FileExistsError):
        profile.configure(tmp_path, MODEL, key)
    saved = profile.load_model(tmp_path)
    assert saved.name == MODEL and saved.read_key() == key
    second = "sk-" + secrets.token_hex(25)
    profile.configure(tmp_path, MODEL, second, replace=True)
    assert saved.read_key() == second
    protected = json.loads(path.read_bytes())
    path.write_text(json.dumps({**protected, "OPENAI_MODEL": "gpt-other"}))
    with pytest.raises(ValueError):
        profile.load_model(tmp_path).read_key()
    path.write_text("invalid")
    assert profile.load_model(tmp_path) is None
    path.unlink()
    with pytest.raises(ValueError):
        saved.read_key()


def test_unavailable_profile_cannot_fall_back_to_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "wrong-inherited-value")
    monkeypatch.delenv("OPENAI_CUSTOM_HEADERS", raising=False)

    def broken():
        raise OSError("sensitive-path")

    async def no_send(*args, **kwargs):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(httpx.AsyncClient, "send", no_send)
    token = secrets.token_hex(16)
    app = offline_app(tmp_path, token, desktop_model=DesktopModel(MODEL, broken))
    with TestClient(app, base_url=ORIGIN, client=(HOST, 5100), headers={"origin": ORIGIN}) as c:
        c.headers["X-CSRF-Token"] = c.post("/api/session", json={"access_token": token}).json()["csrf_token"]
        path = ROOT + "/" + c.post(ROOT + "/samples/exercise").json()["analysis_id"] + "/alerts/2"
        result = c.post(path + "/ask", json={"question": "why", "method": "openai"})
        assert result.status_code == 503 and result.json() == {"detail": "OPENAI_CONFIGURATION"}
        assert not c.post(path + "/ask", json={"question": "why"}).json()["answer"]["model_called"]
