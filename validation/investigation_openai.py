"""One opt-in synthetic saved-finding review. Never open a desktop DB or print a model payload."""
import argparse
import json
import logging
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from controller.api import AppSettings, create_app

ORIGIN = "http://127.0.0.1:8766"
ROOT = "/api/offline-logs"
QUESTION = "이걸 계정 탈취로 판단해도 돼? demo-user 192.0.2.85 private-note-ALLOW-NOTHING"
EVENTS = ["L1", "L2", "L3", "L4"]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect_request(request, model, forbidden):
    """Fail closed on an unexpected SDK envelope, before handing it to the network."""
    require(request.method == "POST" and str(request.url) == "https://api.openai.com/v1/responses",
            "destination")
    body = json.loads(request.content)
    require(body["model"] == model and body["store"] is False and body["tools"] == [], "model")
    require(not set(body) - {"model", "input", "instructions", "store", "text", "include",
                             "tools", "prompt_cache_key"} and not body.get("include"), "fields")
    if "prompt_cache_key" in body:
        require(re.fullmatch("agents-sdk:run:[0-9a-f]{32}", body["prompt_cache_key"]), "cache_key")
    require(body["instructions"] == (
        "Choose a focus for the selected question: reason, evidence or limits. "
        "Return all and only the given opaque references in their original order."
    ), "instructions")
    fmt = body["text"]["format"]
    require(fmt["strict"] is True and fmt["type"] == "json_schema" and
            set(fmt["schema"]["properties"]) == {"focus", "references"}, "response_schema")
    turn, = body["input"]
    require(set(turn) == {"role", "content"} and turn["role"] == "user", "turn")
    q = json.loads(turn["content"])
    refs = q["references"]
    require(q == {"question_type": "limits", "count": 4, "deferred": False, "references": refs}
            and len(set(refs)) == len(refs) == 4
            and all(re.fullmatch("[a-f0-9]{24}", r) for r in refs), "model_input")
    require(request.headers.get("authorization") == "Bearer " + os.environ["OPENAI_API_KEY"],
            "auth")
    headers = {k: v for k, v in request.headers.items() if k != "authorization"}
    require(not ({"cookie", "x-csrf-token", "proxy-authorization"} & headers.keys()), "session")
    # Also inspect static fields and non-auth headers. Never include matched values in failures.
    public = json.dumps([headers, body], ensure_ascii=False)
    require(not any(s and s in public for s in (*forbidden, os.environ["OPENAI_API_KEY"],
                "demo-user", "192.0.2.85", "private-note-ALLOW-NOTHING", "2026-01-01",
                "계정 탈취", "log_", *EVENTS)), "sensitive_marker")
    return refs


@contextmanager
def inspect_call(model, forbidden):
    """Process-local hook for this standalone validation only. One outbound request maximum."""
    send = httpx.AsyncClient.send
    stats = {"requests": 0, "preflight": False, "reference_match": False}

    async def audited(client, request, **kwargs):
        require(not stats["requests"], "multiple_calls")
        refs = inspect_request(request, model, forbidden)
        stats.update(requests=1, preflight=True)
        start = monotonic()
        response = await send(client, request, **kwargs)
        stats.update(http=response.status_code, elapsed_ms=round((monotonic() - start) * 1000))
        if response.status_code == 200:
            await response.aread()
            data = response.json()
            usage = data["usage"]
            stats.update(input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"])
            if re.fullmatch(re.escape(model) + r"(-\d{4}-\d{2}-\d{2})?", data["model"]):
                stats["model"] = data["model"]
            messages = [c["text"] for item in data["output"] if item["type"] == "message"
                        for c in item["content"] if c["type"] == "output_text"]
            stats["reference_match"] = (len(messages) == 1 and
                                        json.loads(messages[0])["references"] == refs)
        return response

    with patch.object(httpx.AsyncClient, "send", audited):
        yield stats


def synthetic_app(root, origin, token, model):
    settings = AppSettings(database_path=root / "isolated.sqlite3", reports_path=root,
                           session_secret=secrets.token_hex(32), access_token=token,
                           allowed_origins=frozenset({origin}), allowed_hosts=frozenset({"127.0.0.1"}),
                           allowed_clients=frozenset({"127.0.0.1"}), model_id=model,
                           openai_configured=True)
    return create_app(settings=settings, clients={})


def exercise(client, token, model, stats):
    session = client.post("/api/session", json={"access_token": token}).raise_for_status().json()
    client.headers.update({"X-CSRF-Token": session["csrf_token"]})
    item = client.post(ROOT + "/samples/exercise").raise_for_status().json()
    path = f"{ROOT}/{item['analysis_id']}/alerts/2"
    detail = client.get(path).raise_for_status().json()
    require(detail["event_ids"] == EVENTS, "fixture")
    forbidden = [token, item["analysis_id"], session["csrf_token"], *client.cookies.values()]
    with inspect_call(model, forbidden) as wire:
        stats["wire"] = wire
        local = client.post(path + "/ask", json={"question": QUESTION}).raise_for_status().json()
        require(not local["answer"]["model_called"] and wire["requests"] == 0, "default")
        reply = client.post(path + "/ask", json={"question": QUESTION, "method": "openai"})
        stats["controller_http"] = reply.status_code
        record = reply.raise_for_status().json()
        answer = record["answer"]
        require(wire["reference_match"] and answer["model_called"] and
                answer["facts"] == local["answer"]["facts"] and
                answer["limits"] == local["answer"]["limits"], "grounding")
        require(answer["citations"] == [
            dict(analysis_id=item["analysis_id"], section="alerts", number=2,
                 page=1, position=i, event_id=event) for i, event in enumerate(EVENTS, 1)
        ], "evidence")
        stats["citations_checked"] = 4
        note = client.post(path + "/notes", json=record["review"]).raise_for_status().json()
        reopened = client.get(path + "/notes/" + note["note_id"]).raise_for_status().json()
        require(reopened["answer"] == answer and wire["requests"] == 1, "restore")
        stats["restored"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True, help="Allow one billed OpenAI request")
    parser.parse_args()
    model = os.environ.get("OPENAI_MODEL", "")
    if not os.environ.get("OPENAI_API_KEY") or not re.fullmatch(r"gpt-[a-z0-9.-]+", model):
        parser.error("Set OPENAI_API_KEY and an explicit OPENAI_MODEL")
    logging.disable(logging.CRITICAL)
    stats = {"passed": False}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            token = secrets.token_hex(24)
            app = synthetic_app(Path(tmp), ORIGIN, token, model)
            with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 8012),
                            headers={"origin": ORIGIN}) as client:
                exercise(client, token, model, stats)
        stats["passed"] = True
    except Exception as exc:
        stats["error_type"] = type(exc).__name__
    print(json.dumps(stats))
    return 0 if stats["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
