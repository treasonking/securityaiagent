"""Exercise the authenticated desktop job API and strict SDK contract."""
import time
import pytest
from tests.test_incident_intelligence import client,create,populate
from tests.test_dialogue import assistant,mode,API
from controller.network.usage import metrics
from controller.network import intelligence
from datetime import datetime

S=dict(workspace=True,period=dict(period="today",nature="synthetic"))


def start(c,text,sel=S,method="records",choice="ask",**kwargs):
    r=c.post(API+"/agent/start",json=dict(selection=sel,prompt=dict(question=text,method=method),
                                          period_choice=choice,**kwargs))
    if r.status_code!=200:
        return r
    key=r.json()["id"]
    for _ in range(500):
        item=c.get(API+"/agent/jobs/"+key).raise_for_status().json()
        if item["status"] not in ("planning","reading","writing"):
            return item
        time.sleep(.02)
    pytest.fail("timeout")


@pytest.fixture
def sample(client,monkeypatch):
    t=int(datetime(2026,12,30,12,0).timestamp())
    monkeypatch.setattr(intelligence,"local_now",lambda:t)
    populate(client.app.state.network.store,t)
    a=create(client,t-90,kind="auth_success")
    b=create(client,t-60,kind="new_asset")
    old=create(client,t-86450,kind="auth_success")
    return client,t,a,b,old


def test_conflict_and_snapshot(sample):
    c,t,a,b,old=sample
    q="어제 발생한 사건을 알려줘"
    blocked=start(c,q)
    assert blocked["status"]=="held" and not blocked["steps"] and blocked["answer"]["choices"]
    screen=start(c,q,choice="screen")
    by_question=start(c,q,choice="question")
    assert screen["answer"]["incidents"][0]["id"]==b["id"]
    assert by_question["answer"]["incidents"][0]["id"]==old["id"]
    create(c,t-4)
    again=start(c,"같은 근거로 쉽게 설명해줘",rephrase=screen["id"])
    assert again["answer"]["observations"]==screen["answer"]["observations"]
    assert again["answer"]["incidents"]==screen["answer"]["incidents"]
    assert again["answer"]["analysis_plan"]["source"]=="snapshot"
    actual=dict(workspace=True,period=dict(period="today",nature="actual"))
    assert start(c,"설명해줘",actual,rephrase=again["id"]).status_code==409
    assert start(c,"실제 자료로 전환해줘")["answer"]["clarification_required"]
    assert c.post(API+"/agent/reset",json={"selection":S}).json()==[]
    assert start(c,"첫 번째 사건을 설명해줘")["status"]=="held"
    assert start(c,"설명해줘",rephrase=screen["id"]).status_code==404


def test_ordered_conversation(sample):
    c,t,a,b,old=sample
    assert start(c,"오늘 어떤 일이 있었어?")["answer"]["incidents"][0]["id"]==b["id"]
    important=start(c,"그중에서 중요한 것만 알려줘.")
    assert [r["id"] for r in important["answer"]["incidents"]]==[a["id"]]
    create(c,t-1)
    selected=start(c,"첫 번째 사건을 자세히 설명해줘.")
    assert selected["answer"]["case_id"]==a["id"]
    assert start(c,"어제도 비슷한 일이 있었어?")["status"]=="held"
    other=start(c,"어제도 비슷한 일이 있었어?",choice="question")
    assert c.get(API+"/agent/usage").json()[0]["metrics"]["total_tokens"]==0
    assert other["answer"]["incidents"][0]["id"]==old["id"]
    for q,fmt in [("그걸 일반인도 이해하게 설명해줘.","prose"),("지금까지 내용을 표로 정리해줘.","table"),
                  ("보고서로 만들어줘.","report")]:
        j=start(c,q)
        plan=j["answer"]["analysis_plan"]
        assert plan["selected_incident"]==a["id"] and plan["follow_up_context"]
        assert plan["time_range"]==other["answer"]["analysis_plan"]["time_range"]
        assert plan["output_format"]==fmt and plan["requested_detail_level"]=="beginner"
        if fmt=="report":
            assert j["answer"]["text"].count("조사 보고서")==1


def test_distinct(sample):
    c=sample[0]
    qs=["설명해줘","쉽게 설명해줘","전문가 수준으로 설명해줘","왜 그렇게 판단했어?","근거만 알려줘","세 줄로 요약해줘"]
    answers=[start(c,q)["answer"] for q in qs]
    assert len({r["text"] for r in answers})==6
    assert len(answers[-1]["text"].splitlines())==3 and not answers[-2]["possible"]


def test_planner_sdk_and_no_authority(assistant,monkeypatch):
    c,_,log=assistant
    populate(c.app.state.network.store,int(time.time()))
    mode(c)
    selection=dict(workspace=True,period=dict(period="week",nature="synthetic"))
    def completion(p):
        if "hints" in p:
            return dict(p["hints"],intent="compare",requested_metrics=["incidents","failures"])
        return dict(text="실습 자료에서 로그인 실패를 관측했습니다.",rows=[],references=p["references"],
                    basis=list(p["facts"]),limitation="직접적인 영향은 알 수 없습니다.")
    monkeypatch.setattr("validation.dialogue_double.completion",completion)
    job=start(c,"로그와 장비를 함께 대조해줘.",selection,method="openai")
    assert job["status"]=="done" and job["usage"]["requests"]==2
    plan=job["answer"]["analysis_plan"]
    assert plan["source"]=="model" and plan["requested_metrics"]==["incidents","failures"]
    assert job["metrics"]["total_tokens"]==4
    assert "PRIVATE_" not in str(log) and "SECRET_TEXT" not in str(log)
    assert "hints" in log[0] and "facts" in log[1]
    prior=len(log)
    result=start(c,"오늘 알려줘",selection,method="openai")
    assert result["status"]=="held" and len(log)==prior
    monkeypatch.setattr("validation.dialogue_double.completion",lambda p:dict(completion(p),sql="disallowed"))
    job=start(c,"자료를 함께 비교해줘",selection,method="openai")
    assert job["status"]=="failed" and job["answer"] is None and not job["steps"]
    assert c.get(API+"/mode").json()["method"]=="openai"


def test_cost_and_unknown_rate():
    args=dict(input_tokens=1000000,output_tokens=1000000)
    assert metrics("gpt-4.1-mini",args,9)["estimated_usd"]==2
    assert metrics("gpt-5.4-mini",args,9)["estimated_usd"]==5.25
    assert metrics("test",args,9)["estimated_usd"] is None
    assert metrics("gpt-4.1-mini",args,9,True)["estimated_usd"] is None


def test_metrics_follow_the_question(sample):
    c,t,*_=sample
    # populate creates a standalone alert in addition to the two cases made today.
    # Independently count alert rows and incidents before asking the assistant.
    with c.app.state.network.store.read() as db:
        start_today=t-12*3600
        assert db.execute("SELECT count(*) FROM net_alerts WHERE last_at>=?",(start_today,)).fetchone()[0]==3
        assert db.execute("SELECT count(*) FROM net_alerts WHERE last_at<?",(start_today,)).fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM net_cases WHERE last_at>=?",(start_today,)).fetchone()[0]==2
    alert=start(c,"오늘과 어제의 경보 수를 비교해줘.")["answer"]
    assert "경보 · 현재 3건, 비교 1건" in alert["text"]
    assert "판단할 수 없습니다" in alert["text"]
    assert "인증 실패" not in alert["text"]
    device=start(c,"등록된 기기 목록에 변화가 있었니?")["answer"]
    assert "등록 1대" in device["text"] and "인증 실패" not in device["text"]
    assert "송수신" not in start(c,"최근 12시간 로그 건수")["answer"]["text"]
    start(c,"오늘 사건 목록")
    proof=start(c,"첫 번째 사건의 근거만 알려줘.")["answer"]
    assert not proof["possible"] and not proof["recommendation"] and "근거 시각" in proof["text"]
    q=start(c,"오늘 인증 실패 기록 24건을 시간순으로 정리해줘.")
    evidence=q["answer"]["evidence_events"]
    assert len(evidence)==3 and [e["at"] for e in evidence]==sorted(e["at"] for e in evidence)
    again=start(c,"같은 근거로 다시 쉽게 설명해줘.",rephrase=q["id"])["answer"]
    assert "인증 실패 3건" in again["text"] and again["evidence_events"]==evidence
    assert again["analysis_plan"]["time_range"]==q["answer"]["analysis_plan"]["time_range"]
