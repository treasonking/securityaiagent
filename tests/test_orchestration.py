import asyncio
import json
import time

import pytest

from controller import code_review, security_controls
from controller.orchestrator import Plan
from scripts.serve_offline_logs import offline_app
from tests.test_dialogue import API, assistant, login, mode, connect
from tests.test_integrated import loaded
from validation.agent_quality import PROMPTS, scripted


def run(c, scope, text, method="records", review=None):
    job = c.post(API + "/agent/start", json=dict(selection=scope, review=review,
                 prompt=dict(method=method, question=text))).raise_for_status().json()
    for _ in range(300):
        job = c.get(API + "/agent/jobs/" + job["id"]).raise_for_status().json()
        if job["status"] not in ("planning", "reading", "writing"):
            return job
        time.sleep(.01)
    pytest.fail("job timeout")


def test_selected_reads_and_restart(assistant, tmp_path):
    c, token, log = assistant
    sel = loaded(c)
    job = run(c, sel, "이전 평가와 현재 평가를 비교하고 방어 로그와 연결해줘")
    assert job["status"] == "done" and "RESOLVED" in job["answer"]["text"]
    assert [s["name"] for s in job["steps"]] == [
        "compare_assessments", "correlate_saved_observations", "get_assessment_detail",
        "get_assessment_evidence", "get_alert_detail"]
    assert job["steps"][3]["count"] == 22 and len(job["plans"]) == 2
    assert run(c, sel, "보고서 초안")["steps"][0]["count"] == 11
    assert run(c, sel, "메모")["status"] == "held"
    assert run(c, dict(workspace=True), "이전 평가와 비교")["status"] == "held"
    assert not log
    assert c.post(API + "/agent/history", json={"selection": dict(sel, number=2)}).json() == []
    url = API + "/agent/jobs/" + job["id"]
    for _ in range(2):
        assert c.post(url + "/save").json()["saved"]
    assert c.post(API + "/agent/reset", json={"selection": sel}).json() == []
    assert c.get(url).status_code == 404
    with connect(offline_app(tmp_path, token)) as other:
        login(other, token)
        assert other.get(url).status_code == 404
        saved = other.get(API + "/controls").json()["saved"]
        assert len(saved) == 1 and saved[0]["answer"] == job["answer"]
        assert not other.app.state.repository.agent_results("other")
        assert other.get(API + "/overview").json()["alerts"] == 1


def test_planner_and_followup(assistant, monkeypatch):
    c, _, log = assistant
    monkeypatch.setattr("validation.dialogue_double.completion", scripted)
    sel = loaded(c)
    mode(c)
    job = run(c, sel, PROMPTS[7], "openai")
    assert job["status"] == "done" and job["usage"]["requests"] == 4
    assert job["plans"] == [["compare_assessments"], ["get_assessment_evidence"]]
    assert "RESOLVED" in log[1]["results"]["compare_assessments"]
    assert run(c, sel, PROMPTS[5], "openai")["answer"]["context_pairs"] == 1
    assert run(c, dict(sel, number=2), PROMPTS[5], "openai")["answer"]["context_pairs"] == 0
    assert not any(value in json.dumps(log) for value in [*sel["runs"], sel["analysis"], "training-node"])
    assert run(c, sel, "한도 오류", "openai")["error"] == "OPENAI_LIMIT"
    assert c.get(API + "/mode").json()["method"] == "openai"


def test_cancel_and_repeat(assistant, monkeypatch):
    c, _, log = assistant
    mode(c)
    sel = loaded(c)

    async def repeat(*args, **kwargs):
        return Plan(tools=["list_network_alerts"], done=False)

    monkeypatch.setattr("controller.orchestrator.run_structured", repeat)
    job = run(c, sel, "확인", "openai")
    assert len(job["steps"]) == 1 and job["error"] == "PLAN_LIMIT_OR_REPEAT"
    assert c.post(API + "/agent/jobs/" + job["id"] + "/save").status_code == 409

    async def wait(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr("controller.orchestrator.run_structured", wait)
    body = dict(selection=sel, prompt=dict(method="openai", question="확인"))
    start = API + "/agent/start"
    url = API + "/agent/jobs/" + c.post(start, json=body).json()["id"]
    assert c.post(start, json=body).status_code == 409
    assert c.post(url + "/cancel").json()["status"] == "cancelled"
    assert c.get(url).json()["steps"] == []
    assert not log


def test_review_scope_no_source_and_permissions(assistant, monkeypatch):
    c, _, log = assistant
    url = API + "/controls/review"
    data = dict(files=[dict(path="backend/control.py", text="print(email)\npassword='SyntheticNeverEcho'\n")],
                diff="+++ b/ui/test.ts\n@@ -8,0 +9,2 @@\n+console.log(token)\n+mask(name)")
    assert c.post(url, json=data, headers={"X-CSRF-Token": "invalid"}).status_code == 403
    report = c.post(url, json=data).raise_for_status().json()
    assert sorted(r["line"] for r in report["findings"]) == [1, 2, 9, 10]
    assert "SyntheticNeverEcho" not in str(report)
    assert "print(email)" not in str(report)
    job = run(c, dict(workspace=True), "프로젝트 보안 정책과 개인정보를 검토해줘", review=report["id"])
    assert job["status"] == "done"
    assert "로그 최소화 2건" in job["answer"]["text"] and "UNCHANGED" in job["answer"]["text"]
    assert "control.py" not in str(job)
    mode(c)
    def read(payload):
        if "available" in payload:
            done = bool(payload["results"])
            return dict(done=done, tools=[] if done else ["get_security_review_summary"])
        return dict(format="prose", text="{{get_security_review_summary}}", rows=[],
                    limitation="직접 확인 필요", references=payload["references"])
    monkeypatch.setattr("validation.dialogue_double.completion", read)
    assert run(c, dict(workspace=True), "로그에 개인정보가 남아?", "openai", report["id"])["status"] == "done"
    assert all(x not in str(log) for x in ("control.py", "test.ts", "SyntheticNeverEcho", "print(email)"))
    old = API + "/agent/jobs/" + job["id"]
    sample = c.post(API + "/controls/sample").raise_for_status().json()
    assert c.get(old).status_code == 404
    for row in sample["findings"]:
        line = (code_review.ROOT / row["path"]).read_text("utf-8").splitlines()[row["line"] - 1]
        assert next(p for k, _, p, *_ in code_review.PATTERNS if k == row["key"]).search(line)
    assert sample["files"] == 5 and sample["findings"]
    assert c.post(url, json=dict(files=[], diff="x" * (code_review.LIMIT+1))).status_code == 413
    c.delete("/api/session")
    assert c.get(API + "/controls").status_code == c.post(url, json=data).status_code == 401


@pytest.mark.parametrize("path", ["../x.py", "/file.js", "C:/x.ts", "https://url", ".env", "bad.exe"])
def test_unsafe_labels(path):
    with pytest.raises(ValueError):
        code_review.inspect([dict(path=path, text="hello")])


@pytest.mark.parametrize("path", ["a.py", "a.js", "a.ts", "a.json", "b.yml", "b.yaml", ".env.example"])
def test_formats_passive(path):
    rows = code_review.inspect([dict(path=path, text="raise AssertionError()\nDEBUG=true")])
    assert rows["findings"][0]["line"] == 2 and len(rows["unknown"]) == 9


def test_regression_states():
    states = security_controls.compare(dict(admin=["FAIL", 1], user=["PASS", 1], logs=["FAIL", 2]),
                                      dict(admin=["PASS", 1], user=["FAIL", 1], logs=["FAIL", 2]))
    assert [r["change"] for r in states][:4] == ["RESOLVED", "REGRESSION", "INCONCLUSIVE", "UNCHANGED"]
    assert sum(r["cases"] for r in security_controls.snapshot()) == 16


def test_no_unregistered_plan():
    with pytest.raises(ValueError):
        Plan(tools=["exec"], done=False)
    with pytest.raises(ValueError):
        Plan(tools=["get_alert_detail"]*2, done=False)

@pytest.mark.parametrize("question", ["인용 오류", "수치 오류"])
def test_no_save_for_wrong_evidence(assistant, monkeypatch, question):
    c, _, _ = assistant
    mode(c)
    def reply(payload):
        if "available" in payload:
            done = bool(payload["results"])
            return dict(done=done, tools=[] if done else ["get_assessment_detail"])
        return dict(format="prose", text="{{get_assessment_detail}}", rows=[],
                    limitation="선택 범위", references=payload["references"])
    monkeypatch.setattr("validation.dialogue_double.completion", reply)
    job = run(c, loaded(c), question, "openai")
    assert job["error"] == "UNVERIFIED_ANSWER" and job["answer"] is None
    assert c.post(API + "/agent/jobs/" + job["id"] + "/save").status_code == 409

def test_types_and_reference_are_not_literal_credentials():
    data = code_review.inspect([dict(path="api.ts", text="accessToken: string;\naccess_token: accessToken")])
    assert not data["findings"]
    for path in ["config.yaml", ".env.example", "env.json"]:
        result = code_review.inspect([dict(path=path, text='{"password": "NotForOutput"}')])
        assert result["findings"][0]["key"] == "config"
        assert "NotForOutput" not in str(result)

def test_sentence_after_fact_expansion(assistant, monkeypatch):
    c, _, _ = assistant
    monkeypatch.setattr("validation.dialogue_double.completion", scripted)
    mode(c)
    answer = run(c, loaded(c), PROMPTS[3], "openai")["answer"]
    assert answer["format"] == "sentence" and answer["text"].count(".") == 1
    assert all(value in answer["text"] for value in ("VULNERABLE", "BLOCKED_BY_ACCESS_CONTROL"))
    from controller import grounded_answer as llm
    result = llm.Completion(format="sentence", text="{{summary}}입니다.", rows=[],
                            references=[], limitation="선택한 자료만 확인했습니다.")
    payload = dict(question=PROMPTS[3], scope="workspace", references=[],
                   facts=dict(summary="관측 간격 0.5초. 같은 장비입니다."))
    rendered = llm.validate(result, payload)["text"]
    assert "0.5초" in rendered and ". " not in rendered
