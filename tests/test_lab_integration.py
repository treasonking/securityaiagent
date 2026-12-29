import json
from pathlib import Path
import secrets
import sqlite3

import httpx
import pytest

from controller import assessment_reader as reader, lab_import, model_catalog
from controller.analysis_scope import conflicts
from controller.log_investigation import DesktopModel
from controller.repository import Repository
from scripts.serve_offline_logs import offline_app
from tests.test_dialogue import API, BASE, assistant, connect, login, mode
from tests.test_integrated import loaded, review
from tests.test_orchestration import run
from validation.model_comparison import Meter, metrics

VM = Path("reports/operator_resource_vm_20261107")
HISTORY = Path("reports/operator_workspace_20261115")
LOG = Path("offline_detection/samples/linked.jsonl")
PREVIEW = API + "/imports/preview"
COMMIT = API + "/imports/commit"


def archived(case="vulnerable-function"):
    root = next((VM / case).glob("run_*/report.json")).parent
    return {k: (root / name).read_text("utf-8") for k, name in [
        ("report", "report.json"), ("contract", "verification_contract.json"),
        ("evidence", "evidence.json"), ("replay", "../replay.json")]}


def test_batch_and_restart(assistant, tmp_path):
    c, token, requests = assistant
    raw = archived()
    before = json.loads(raw["report"])
    original = json.loads(raw["evidence"])
    events = [json.loads(line) for line in LOG.read_text().splitlines()]
    for n, event in enumerate(events):
        event.update(time=before["started_at"], run_id=before["run_id"], evidence_id=original[n]["evidence_id"])
    # Preserve causal ordering of failures before the success.
    from datetime import datetime, timedelta
    for n, event in enumerate(events):
        event["time"] = (datetime.fromisoformat(before["started_at"]) + timedelta(seconds=n)).isoformat()
    batch = [raw, archived("fixed-function"), {"log": "\n".join(map(json.dumps, events))}]
    assert c.post(PREVIEW, json={"batch": batch}, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    p = c.post(PREVIEW, json={"batch": batch}).raise_for_status().json()
    assert p["allowed"] and p["ready"] == 3
    assert not c.get(API + "/imports").json()
    payload = dict(batch=batch, digest=p["digest"])
    assert c.post(COMMIT, json=dict(payload, batch=list(reversed(batch)))).status_code == 409
    result = c.post(COMMIT, json=payload).raise_for_status().json()
    assert result["imported"] == 3
    assert c.post(COMMIT, json=payload).status_code == 409
    assert {row["status"] for row in c.post(PREVIEW, json={"batch": batch}).json()["rows"]} == {"duplicate"}
    scope = dict(workspace=True, runs=[row["run"] for row in result["rows"][:2]],
                 analysis=result["rows"][2]["analysis"])
    view = review(c, scope)
    assert [i["control"] for i in view["items"]] == ["CONTROL_FAILED", "CONTROL_BLOCKED"]
    assert view["comparison"]["status"] == "RESOLVED"
    assert view["observation"]["telemetry"] == "ALERT_OBSERVED"
    assert view["observation"]["events"] == 4
    assert len(view["items"][0]["evidence"]) == 11
    assert run(c, scope, "이번 모의훈련 결과를 종합적으로 평가해줘.")["status"] == "done"
    changed = dict(raw, report=json.dumps(dict(before, warnings=["different"])))
    assert c.post(PREVIEW, json={"batch": [changed]}).json()["rows"][0]["status"] == "conflict"
    assert not requests
    with connect(offline_app(tmp_path, token)) as other:
        assert other.get(API + "/imports").status_code == 401
        login(other, token)
        assert len(other.get(API + "/imports").json()) == 3
        assert review(other, scope)["items"] == view["items"]
        with other.app.state.repository._connect() as db:
            stored = db.execute("SELECT projection FROM lab_imports WHERE projection IS NOT NULL").fetchone()[0]
            assert "session_binding" not in stored and "proof_digest" not in stored


def test_incomplete_and_conflicting_export(assistant):
    c, _, _ = assistant
    raw = archived()
    cases = [
        (dict(raw, evidence="[]"), "missing_evidence"),
        (dict(raw, replay=json.dumps(dict(json.loads(raw["replay"]), verdict="INCONCLUSIVE"))), "verification_failed"),
        (dict(raw, report=json.dumps(dict(json.loads(raw["report"]), verdict="INCONCLUSIVE"))), "verification_failed"),
        (dict(raw, contract='{"token":"should-never-echo"}'), "invalid"),
        ({"log": '{"id":"invalid","password":"should-never-echo"}'}, "invalid"),
        ({"path": "not-a-server-input"}, "invalid"),
        ({"replay": raw["replay"]}, "missing_report"),
        ({"report": raw["report"], "evidence": raw["evidence"]}, "missing_contract"),
    ]
    for bad, reason in cases:
        batch = [archived("fixed-mcp"), bad]
        p = c.post(PREVIEW, json={"batch": batch}).json()
        assert not p["allowed"] and p["rows"][1]["status"] == reason
        assert "should-never-echo" not in str(p)
        assert c.post(COMMIT, json={"batch": batch, "digest": p["digest"]}).status_code == 409
    assert c.get(API + "/imports").json() == []


def test_projection_only_is_held(assistant):
    c, _, _ = assistant
    doc = next(HISTORY.rglob("reproduction.json")).read_text("utf-8")
    batch = [dict(reproduction=doc)]
    first = c.post(PREVIEW, json={"batch": batch}).json()
    assert first["rows"][0]["state"] == "withheld"
    c.post(COMMIT, json={"batch": batch, "digest": first["digest"]}).raise_for_status()
    item = review(c, dict(workspace=True, runs=[first["rows"][0]["run"]]))["items"][0]
    assert item["control"] == item["verdict"] == "INCONCLUSIVE" and len(item["evidence"]) == 11


def test_rollback_on_write_error(tmp_path, monkeypatch):
    repo = Repository(tmp_path / "old.db")
    lib = reader.Library(tmp_path, repo, "owner")
    batch = [archived(), {"log": LOG.read_text()}]
    p = lab_import.publish(lib, batch)
    original = lab_import.analyze

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise sqlite3.IntegrityError("test")

    monkeypatch.setattr(lab_import, "analyze", fail)
    with pytest.raises(sqlite3.IntegrityError):
        lab_import.publish(lib, batch, p["digest"])
    assert not lib.imported() and repo.dashboard("owner")["analyses"] == 0


def test_migration_preserves_old_history(tmp_path):
    path = tmp_path / "existing.db"
    old = Repository(path)
    old.save_agent_result("historical", "before", {"status": "done"})
    with old._connect() as db:
        db.execute("DROP TABLE lab_imports")
        db.execute("DELETE FROM schema_version WHERE version=5")
    current = Repository(path)
    assert current.agent_results("historical")[0]["status"] == "done"
    assert reader.Library(tmp_path, current, "historical").imported() == {}


def test_discovery_session_isolation(tmp_path, monkeypatch):
    calls = []

    async def available(_self, request):
        assert str(request.url) == "https://api.openai.com/v1/models" and request.method == "GET"
        assert not request.content
        calls.append(1)
        return httpx.Response(200, json={"data": [{"id": "gpt-5.4-mini"}, {"id": "gpt-allowed"},
                                                 {"id": "not-configured"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", available)
    token = secrets.token_hex(16)
    model = DesktopModel("gpt-4.1-mini", lambda: "dummy", ("gpt-allowed",), True)
    app = offline_app(tmp_path, token, desktop_model=model)
    with connect(app) as c:
        login(c, token)
        assert not c.get(API + "/mode").json()["available"]
        assert c.post(API + "/mode", json={"method": "openai"}).status_code == 403
        assert not calls
        assert c.post(API + "/models/check").json()["available"] == ["gpt-5.4-mini", "gpt-allowed"]
        for name in ("not-configured", "gpt-4.1-mini"):
            assert c.post(API + "/mode", json=dict(method="openai", model=name)).status_code == 403
        assert c.post(API + "/mode", json=dict(method="openai", model="gpt-allowed")).json()["model"] == "gpt-allowed"
        assert c.get(API + "/mode").json()["model"] == "gpt-allowed"
        assert mode(c, "records") == "records"
        with connect(app) as other:
            login(other, token)
            assert other.get(API + "/mode").json()["available"] == []
    assert calls == [1]


def test_budget_and_conflicting_claims():
    meter = Meter({"gpt-x": (1, 1)}, .02, 10)
    meter.reserve("gpt-x", 720)
    with pytest.raises(ValueError):
        meter.reserve("gpt-x", 192)
    assert meter.total == 1 and metrics([])["completion"] is None
    assert conflicts("평가 A에서는 교차 조회가 허용되었습니다.", {"detail": "평가 A · BLOCKED_BY_ACCESS_CONTROL"})
    assert conflicts("연관 경보가 발생했습니다.", {})
    assert not conflicts("연관 경보가 발생했습니다.", {"correlate_saved_observations": "연관 경보 1건"})


def test_missing_defense_is_not_a_detection_failure(assistant):
    c, _, _ = assistant
    scope = loaded(c, "normal")
    assert review(c, scope)["observation"]["telemetry"] == "INSUFFICIENT_TELEMETRY"
    result = run(c, scope, "모의훈련을 종합 평가해줘.")
    assert result["status"] == "held" and "correlate_saved_observations" in result["answer"]["missing"]
    raw = LOG.read_text().splitlines()[0]
    scope["analysis"] = c.post(BASE, content=raw,
        headers={"content-type": "application/x-ndjson"}).raise_for_status().json()["analysis_id"]
    assert review(c, scope)["observation"]["telemetry"] == "NO_MATCHING_ALERT"
