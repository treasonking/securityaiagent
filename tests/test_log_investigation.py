"""All records here are synthetic, stored in temporary SQLite files."""
import json
import secrets
import sqlite3

import pytest
from fastapi.testclient import TestClient

from controller import log_investigation as investigation
from controller.api import AppSettings, create_app
from controller.offline_logs import SAMPLES
from scripts.serve_offline_logs import HOST, ORIGIN, offline_app


ROOT = "/api/offline-logs"
TAKEOVER = "이걸 계정 탈취로 판단해도 돼?"


def connect(app):
    return TestClient(app, base_url=ORIGIN, client=(HOST, 8012), headers={"origin": ORIGIN})


def login(c, token):
    response = c.post("/api/session", json={"access_token": token})
    c.headers.update({"X-CSRF-Token": response.json()["csrf_token"]})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    token = secrets.token_hex(16)
    with connect(offline_app(tmp_path, token)) as c:
        login(c, token)
        yield c


def sample(c, name="exercise", item="alerts/2"):
    result = c.post(ROOT + "/samples/" + name).raise_for_status().json()
    return ROOT + "/" + result["analysis_id"] + "/" + item


def ask(c, path, question=TAKEOVER, **options):
    return c.post(path + "/ask", json=dict(question=question, **options))


def check_refs(c, path, answer):
    assert answer["citations"]
    for ref in answer["citations"]:
        assert path == f"{ROOT}/{ref['analysis_id']}/{ref['section']}/{ref['number']}"
        page = c.get(path, params={"page": ref["page"]}).raise_for_status().json()
        assert page["event_ids"][ref["position"] - 1] == ref["event_id"]


@pytest.mark.parametrize("question,focus", [
    ("왜 경보가 떴어?", "reason"), ("어떤 근거가 있어?", "evidence"),
    ("이 기록으로 무엇까지 판단할 수 있어?", "limits"), (TAKEOVER, "limits"),
])
def test_stored_login_observations(client, question, focus, monkeypatch):
    async def forbidden(*args):
        pytest.fail("model called without consent")
    monkeypatch.setattr(investigation, "model_focus", forbidden)
    path = sample(client)
    result = ask(client, path, question).raise_for_status().json()
    answer = result["answer"]
    assert answer["question"] == question and answer["focus"] == focus
    assert not answer["model_called"] and answer["method"] == "records"
    assert "계정 탈취를 확정할 수 없습니다" in answer["limits"]
    assert "실패 3회" in answer["facts"]["values"]
    actual = client.get(path).json()
    assert all(value == actual[k] for k, value in answer["facts"].items())
    check_refs(client, path, answer)
    assert [ref["event_id"] for ref in answer["citations"]] == ["L1", "L2", "L3", "L4"]
    assert client.get(path + "/notes").json()["items"] == []
    assert not client.get("/api/config").json()["offline_logs"]["investigation_model"]
    assert ask(client, path, method="openai").status_code == 403


def test_baseline_counts_and_other_rules(client):
    for n in [1, 2, 3]:
        path = sample(client, "normal", f"deferred/{n}")
        answer = ask(client, path, "무슨 표본이 부족해?").json()["answer"]
        assert f"{4-n}개 구간 부족" in answer["lead"]
        assert f"과거 3개 구간이 필요하지만 {n-1}개" in answer["limits"]
        assert "현재 구간은 기준선에 포함되지" in answer["limits"]
        check_refs(client, path, answer)
    for n, limit in [(1, "침입 성공"), (3, "정보 유출")]:
        answer = ask(client, sample(client, item=f"alerts/{n}")).json()["answer"]
        assert limit in answer["limits"]


def test_repeated_ids_do_not_authorize_another_item(client):
    first, other = sample(client), sample(client)
    assert client.get(first).json()["event_ids"] == client.get(other).json()["event_ids"]
    review = ask(client, first).json()["review"]
    for wrong in [other, first.replace("alerts/2", "alerts/1"), first.replace("alerts", "deferred")]:
        assert client.post(wrong + "/notes", json=review).status_code == 409
        assert client.get(wrong + "/notes").json()["items"] == []
    for field, value in [("question", "changed"), ("focus", "evidence"), ("method", "openai")]:
        assert client.post(first + "/notes", json={**review, field: value}).status_code == 409
    assert client.post(first + "/notes", json=dict(review, citations=["missing"])).status_code == 422
    assert client.post(first + "/notes", json=dict(review, answer="forged")).status_code == 422
    note = client.post(first + "/notes", json=review).json()
    assert client.post(first + "/notes", json=review).json() == note
    assert len(client.get(first + "/notes").json()["items"]) == 1
    assert client.get(other + "/notes/" + note["note_id"]).status_code == 404
    assert client.get(first + "/notes/unknown").status_code == 422


def test_evidence_changed_before_or_after_save(client):
    path = sample(client)
    answer = ask(client, path).json()
    key = client.post(path + "/notes", json=answer["review"]).json()["note_id"]
    pending = ask(client, path, "어떤 근거가 있어?").json()["review"]
    with client.app.state.repository._connect() as db:
        db.execute("UPDATE log_evidence_pages SET ids_json=? WHERE section='alerts' AND number=2",
                   (json.dumps(["L1", "L2", "L3", "missing"]),))
    assert client.post(path + "/notes", json=pending).status_code == 409
    assert client.get(path + "/notes/" + key).status_code == 409
    assert len(client.get(path + "/notes").json()["items"]) == 1


def test_permission_and_input_checks(tmp_path):
    token = secrets.token_hex(16)
    with connect(offline_app(tmp_path, token)) as c:
        path = ROOT + "/log_" + "a"*32 + "/alerts/2"
        assert c.get(path + "/notes").status_code == 401
        assert ask(c, path).status_code == 401
        login(c, token)
        path = sample(c)
        assert ask(c, path, "   ").status_code == 422
        assert ask(c, path, "A" * 501).status_code == 422
        assert ask(c, path, page=0).status_code == 422
        assert ask(c, path, page=2).status_code == 404
        assert ask(c, path, event_id="missing").status_code == 422
        preview = ask(c, path).json()
        for headers in [{"Origin": "https://invalid.test"}, {"X-CSRF-Token": "bad"}]:
            assert c.post(path + "/notes", json=preview["review"], headers=headers).status_code == 403
            assert c.post(path + "/ask", json={"question": TAKEOVER}, headers=headers).status_code == 403
        c.post(path + "/notes", json=preview["review"]).raise_for_status()
        with c.app.state.repository._connect() as db:
            db.execute("UPDATE log_analyses SET owner_id='other'")
        assert ask(c, path).status_code == 404
        assert c.get(path + "/notes").json()["items"] == []


def test_non_first_page_and_reopen(client):
    event = json.loads(SAMPLES["exercise"].read_bytes().splitlines()[0])
    rows = [dict(event, id=f"x{i:03}", dst_port=p) for i, p in enumerate([1, 2] + [1]*42 + [3])]
    data = "\n".join(json.dumps(r) for r in rows)
    result = client.post(ROOT, content=data, headers={"content-type": "application/x-ndjson"}).json()
    path = ROOT + "/" + result["analysis_id"] + "/alerts/1"
    preview = ask(client, path, "어떤 근거가 있어?", page=3).json()
    note = client.post(path + "/notes", json=preview["review"]).json()
    assert "citations" not in client.get(path + "/notes").text
    saved = client.get(path + "/notes/" + note["note_id"]).json()["answer"]
    assert len(saved["citations"]) == 5
    assert saved["citations"][0]["event_id"] == "x040"
    check_refs(client, path, saved)


def test_v3_migration_and_restart_with_new_login_key(tmp_path):
    # Build the exact prior schema by removing only the new object in this temporary DB.
    token = secrets.token_hex(16)
    with connect(offline_app(tmp_path, token)) as c:
        login(c, token)
        path = sample(c)
        before = c.get(path).json()
    with sqlite3.connect(tmp_path / "history.sqlite3") as db:
        db.execute("DROP TABLE log_notes")
        db.execute("DELETE FROM schema_version WHERE version=4")
    with connect(offline_app(tmp_path, token)) as c:
        login(c, token)
        assert c.get(path).json() == before
        preview = ask(c, path).json()
        note = c.post(path + "/notes", json=preview["review"]).raise_for_status().json()
    new_token = secrets.token_hex(16)
    with connect(offline_app(tmp_path, new_token)) as c:
        login(c, new_token)
        assert c.get(path).json() == before
        assert c.post(path + "/notes", json=preview["review"]).status_code == 409
        assert c.get(path + "/notes").json()["items"][0]["question"] == TAKEOVER
        saved = c.get(path + "/notes/" + note["note_id"]).json()["answer"]
        assert saved == preview["answer"]
        check_refs(c, path, saved)


def test_model_opt_in_redaction_and_scoped_references(tmp_path, monkeypatch):
    calls = []
    async def fake_model(model_id, payload):
        assert model_id == "test-only"
        calls.append(payload)
        refs = payload["references"]
        if len(calls) == 2:
            refs = calls[0]["references"]
        if len(calls) == 3:
            refs = ["fabricated"]
        return investigation.Emphasis(focus="limits", references=refs)

    monkeypatch.setattr(investigation, "model_focus", fake_model)
    token = secrets.token_hex(16)
    settings = AppSettings(database_path=tmp_path / "test.sqlite3", reports_path=tmp_path,
                           session_secret=secrets.token_hex(32), access_token=token,
                           allowed_origins=frozenset({ORIGIN}), model_id="test-only", openai_configured=True)
    with connect(create_app(settings=settings, clients={})) as c:
        login(c, token)
        first, other = sample(c), sample(c)
        assert ask(c, first).is_success and not calls
        preview = ask(c, first, "secretQuestion demo-user 192.0.2.10", method="openai").json()
        assert preview["answer"]["model_called"]
        check_refs(c, first, preview["answer"])
        assert set(calls[0]) == {"question_type", "deferred", "count", "references"}
        assert all(x not in json.dumps(calls) for x in ("secretQuestion", "192.0.2.10", "demo-user",
                                                         "L1", "L2", "L3", "L4", "log_"))
        note = c.post(first + "/notes", json=preview["review"]).json()
        assert c.get(first + "/notes/" + note["note_id"]).json()["answer"] == preview["answer"]
        assert len(calls) == 1
        assert ask(c, other, method="openai").status_code == 502
        assert ask(c, other, method="openai").status_code == 502
        assert c.get(other + "/notes").json()["items"] == []
