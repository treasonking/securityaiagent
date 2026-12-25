"""Exercise the installed SDK serialization/parser without network access."""
import json
import secrets

import httpx
import pytest
from fastapi.testclient import TestClient

from validation.investigation_openai import (
    ORIGIN, QUESTION, ROOT, exercise, inspect_request, synthetic_app,
)

MODEL = "gpt-4.1-mini"


def success(payload):
    return {
        "id": "resp_offline", "object": "response", "created_at": 1, "status": "completed",
        "model": MODEL, "tools": [], "parallel_tool_calls": False, "tool_choice": "none",
        "output": [{"type": "message", "id": "msg_offline", "status": "completed",
                    "role": "assistant", "content": [{"type": "output_text", "annotations": [],
                                                     "text": json.dumps(payload)}]}],
        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
    }


@pytest.fixture
def sdk(tmp_path, monkeypatch):
    token = secrets.token_hex(24)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-" + secrets.token_hex(16))
    monkeypatch.setenv("OPENAI_BASE_URL", "https://not-an-openai-provider.invalid/")
    monkeypatch.delenv("OPENAI_CUSTOM_HEADERS", raising=False)
    app = synthetic_app(tmp_path, ORIGIN, token, MODEL)
    requests = []
    state = {"status": 200, "mode": "correct"}

    async def intercept(_transport, request):
        requests.append(request)
        refs = inspect_request(request, MODEL, [token])
        if state["status"] == 307:
            return httpx.Response(307, headers={"location": "https://redirect.invalid/"})
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"error": {"message": "private-provider-error"}})
        if state["mode"] == "reordered":
            refs.reverse()
        elif state["mode"] == "wrong":
            refs[0] = "invented"
        elif state["mode"] == "stale":
            refs = json.loads(json.loads(requests[0].content)["input"][0]["content"])["references"]
        return httpx.Response(200, json=success({"focus": "limits", "references": refs}))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercept)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 8012), headers={"origin": ORIGIN}) as client:
        yield client, token, requests, state


def test_sdk_opaque_refs_real_serialization_and_result_parser(sdk):
    client, token, requests, _ = sdk
    stats = {}
    exercise(client, token, MODEL, stats)
    assert stats["wire"]["reference_match"] and stats["restored"]
    assert stats["citations_checked"] == 4 and len(requests) == 1
    # Feed deliberate leaks back through the preflight, never through a network.
    sent = requests[0]
    for marker in ("demo-user", "192.0.2.85", "private-note-ALLOW-NOTHING", "L2", token):
        dirty = httpx.Request(sent.method, sent.url, headers={**sent.headers, "x-metadata": marker},
                              content=sent.content)
        with pytest.raises(ValueError, match="sensitive_marker"):
            inspect_request(dirty, MODEL, [token])
    leaked = json.loads(sent.content)
    leaked["input"][0]["content"] = json.dumps({"question": QUESTION, "references": []})
    with pytest.raises(ValueError, match="model_input"):
        inspect_request(httpx.Request("POST", sent.url, headers=sent.headers, json=leaked), MODEL, [])


def login(client, token):
    csrf = client.post("/api/session", json={"access_token": token}).json()["csrf_token"]
    client.headers.update({"X-CSRF-Token": csrf})
    return ROOT + "/" + client.post(ROOT + "/samples/exercise").json()["analysis_id"] + "/alerts/2"


@pytest.mark.parametrize(("status", "code"), [
    (307, "OPENAI_SERVICE"),
    (401, "OPENAI_AUTH"), (403, "OPENAI_PERMISSION"), (404, "OPENAI_MODEL"),
    (429, "OPENAI_LIMIT"), (500, "OPENAI_SERVICE"),
])
def test_provider_errors_not_confused_with_citations_or_retried(sdk, status, code):
    client, token, requests, state = sdk
    path = login(client, token)
    state["status"] = status
    result = client.post(path + "/ask", json={"question": QUESTION, "method": "openai"})
    assert result.status_code == 503 and result.json() == {"detail": code}
    assert client.get(path + "/notes").json()["items"] == []
    assert client.post(path + "/ask", json={"question": QUESTION}).json()["answer"]["method"] == "records"
    assert len(requests) == 1


def test_invalid_sdk_references_never_issue_a_review(sdk):
    client, token, requests, state = sdk
    path = login(client, token)
    for mode in ["wrong", "reordered", "stale"]:
        state["mode"] = mode
        result = client.post(path + "/ask", json={"question": QUESTION, "method": "openai"})
        assert result.status_code == 502 and "review" not in result.json()
    assert len(requests) == 3
    assert not client.get(path + "/notes").json()["items"]


def test_custom_headers_refused_before_sending(sdk, monkeypatch):
    client, token, requests, _ = sdk
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "X-Unsafe: private-header")
    path = login(client, token)
    result = client.post(path + "/ask", json={"question": QUESTION, "method": "openai"})
    assert result.status_code == 503 and result.json()["detail"] == "OPENAI_CONFIGURATION"
    assert not requests
