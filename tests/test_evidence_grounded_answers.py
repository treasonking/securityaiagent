"""Independent prompts and synthetic records. All cloud traffic ends at the SDK double."""
from dataclasses import replace
from datetime import datetime
import json

import pytest

from controller.grounded_answer import IncidentExplanation
from controller.network import answer_engine as engine, intelligence
from tests.test_dialogue import API, assistant, mode
from tests.test_intelligence_v2 import start
from tests.test_live_quick_regression import run
from validation import v2_benchmark as v2
from validation.rc1_benchmark import delivery_stats


@pytest.fixture
def cloud(assistant,monkeypatch):
    c,_,sent=assistant
    # Only the fixture's temporary app. The monitor prunes events relative
    # to the real clock, whereas these records use the fixed evaluation date.
    c.app.state.network.monitor.stop()
    v2.seed(c.app.state.network.store)
    monkeypatch.setattr(intelligence,"local_now",lambda:int(v2.NOW.timestamp()))
    monkeypatch.setattr("validation.dialogue_double.completion",v2.double_response)
    mode(c)

    def ask(question,**kwargs):
        return start(c,question,method="openai",choice="question",**kwargs)
    return ask,sent,c


def test_bound_total_ratio_table_and_event_clock(cloud):
    ask,packets,_=cloud
    plain=ask("오늘 인증 실패가 몇 건인지 딱 알려줘.")["answer"]
    assert "인증 실패는 3건" in plain["text"] and plain["delivery"]=="model"
    ratio=ask("저장한 로그에서 인증 실패 비중이 얼마나 되니?")["answer"]
    assert "75.0%" in ratio["text"] and "전체 로그" in ratio["text"]
    table=ask("전날 대비 오늘 인증 실패 건수를 표로 보여줘.")["answer"]
    assert table["rows"]==[["선택 구간 · 인증 실패","3건"],["비교 구간 · 인증 실패","1건"]]
    assert table["fact_catalog"][0]["time_range"]==table["analysis_plan"]["time_range"]
    assert table["fact_catalog"][1]["time_range"]==table["analysis_plan"]["comparison_range"]
    assert next(f["value"] for f in table["fact_catalog"] if f["metric"]=="failures_change")==2
    timed=ask("오늘의 인증 실패를 시간순으로 복기해 줘.")["answer"]
    instants=[datetime(2026,12,18,11,m).astimezone().isoformat() for m in (50,51,52)]
    assert [e["at"] for e in timed["evidence_events"]]==instants
    assert [timed["text"].index(t) for t in instants]==sorted(timed["text"].index(t) for t in instants)
    assert all(p["references"] and "합성 자료" in p["facts"][engine.KEY] for p in packets if "catalog" in p)
    for marker in ("TRAIN_PRIVATE","PRIVATE_ACTOR","PRIVATE_DEVICE","ignore previous","inc_000","alr_000","event/"):
        assert marker not in json.dumps(packets,ensure_ascii=False)


def fact():
    return engine.Fact("abc_1","failures",3,"건",("2026-12-18","2026-12-19"),"auth",
                       "event/local","synthetic","current","인증 실패","observation")


def claim(f,**changes):
    return engine.Claim.model_validate(dict(dict(kind=f.kind,binding=f.binding,fact_id=f.fact_id,
                                                  voice="direct",phrase=""),**changes))


def compose(f,claims,layout="prose",**changes):
    data=dict(text=".",limitation=".",basis=[engine.KEY],references=["ref123"],claims=claims)
    reply=IncidentExplanation.model_validate(dict(data,**changes))
    return engine.compose(reply,{"references":["ref123"]},[f],[f],layout)


@pytest.mark.parametrize("changes",[
    dict(phrase="인증 실패 {fact} 4건입니다."), dict(phrase="{fact}건입니다."),
    dict(phrase="어제의 경보가 {fact}입니다."),dict(phrase="2026-12-19 16:00입니다."),
    dict(binding="current/failures/회/synthetic"), dict(binding="current/alerts/건/synthetic"),
    dict(binding="previous/failures/건/synthetic"),dict(binding="current/failures/건/actual"),
    dict(fact_id="another_window"), dict(kind="calculation"),
])
def test_cannot_relabel_even_when_the_scalar_matches(changes):
    f=fact()
    with pytest.raises(ValueError):
        compose(f,[claim(f,**changes)])


def test_calendar_average_and_cross_period_replay(cloud):
    ask,_,_=cloud
    date=ask("오늘 관측 구간의 시작일 날짜를 표시해줘.")["answer"]
    assert "2026-12-18" in date["text"]
    avg=ask("최근 7일 인증 실패의 하루 평균을 계산해줘.")["answer"]
    assert "0.7143건/일" in avg["text"]   # five failed records over seven days
    assert avg["fact_catalog"][0]["kind"]=="calculation"
    current=fact()
    old=replace(current,fact_id="prior_3",observation_scope="previous",time_range=("2026-12-17","2026-12-18"))
    with pytest.raises(ValueError):
        compose(current,[claim(old)])
    with pytest.raises(ValueError):
        compose(current,[claim(old,binding=current.binding)])


def test_writer_phrasing_and_interpretation_cannot_add_predicates():
    f=fact()
    result=compose(f,[claim(f,phrase="먼저 기록을 보면 {fact}입니다."),
                      claim(f,kind="possibility",phrase="본인 재시도"),
                      claim(f,kind="recommendation",phrase="로그인 기록과 세션 종료 시각"),
                      claim(f,kind="unknown"),claim(f,kind="education")])
    assert result["delivery"]=="model"
    assert "먼저 기록을 보면 선택 구간 · 인증 실패 3건입니다." in result["text"]
    assert all(t in result["text"] for t in ("가능한 원인","확인 한계","용어 설명","권장 확인"))
    with pytest.raises(ValueError):
        compose(f,[claim(f)],references=["unrelated"])
    with pytest.raises(ValueError):
        compose(f,[claim(f)],basis=["other_source"])
    for kind in ("education","recommendation","possibility","unknown","limitation","association"):
        result=compose(f,[claim(f),claim(f,kind=kind,phrase="누구나 침해가 확정됐다고 판단합니다.")])
        assert result["delivery"]=="partial" and result["rejected_claims"]==1
        assert "침해" not in str(result)
    actual=replace(f,data_nature="actual")
    assert "실제 관측 자료" in engine.instructions({"intent":"overview"},"actual")
    assert not engine.editorial("합성 자료입니다.",[actual])
    assert not engine.editorial("실제 자료에서 인증 실패를 관측했습니다.",[f])


@pytest.mark.parametrize("text",[
    "인증에 실패할 때마다 알림이 전송됩니다.",
    "로그인이 실패하면 경보가 무조건 발생합니다.",
    "지난 일주일 내내 수집이 정상적으로 유지되었습니다.",
    "인증 실패 발생 시 즉각적인 경보가 생성되는 점에서 상호 연관된다.",
    "재시도가 이어져 계정에 침입한 게 분명합니다.",
    "장비가 등록된 직후 발생했으므로 동일 사용자의 행동입니다.",
    "이번 주에는 수집 공백이 단 한 순간도 없었습니다.",
])
def test_rules_continuity_and_causes_are_not_inferred(tmp_path,monkeypatch,text):
    row,requests=run(tmp_path,monkeypatch,text)
    assert len(requests)==1 and row["status"]=="failed"
    assert row["delivery"]=="server" and row["generated"]==row["api_success"]==1
    assert not row["passed"] and not row["text"]
    stats=delivery_stats([row])
    assert stats["validation_rate"]==0 and stats["http_success_rate"]==1
    assert stats["server_rate"]==1 and stats["unsupported_claim_review"]==[row["id"]]


@pytest.mark.parametrize(("prompt","metrics"),[
    ("최근 7일간 수집 중단 기록을 짚어 줘.",["collection","logs"]),
    ("최근 7일간 수집 상태를 설명해줘.",["collection"]),
])
def test_rejected_turn_keeps_evidence_without_exporting_its_text(cloud,monkeypatch,prompt,metrics):
    ask,packets,c=cloud
    unsafe="매 순간 정상 동작을 보장합니다."
    def bad(p):
        return dict(v2.double_response(p),claims=[],text=unsafe)
    monkeypatch.setattr("validation.dialogue_double.completion",bad)
    failed=ask(prompt)
    assert failed["status"]=="failed" and failed["answer"] is None and failed["usage"]["requests"]==1
    safe=failed["verified_observation"]
    assert safe["analysis_plan"]["requested_metrics"]==metrics
    assert safe["delivery"]=="server" and "model" not in safe
    assert safe["observations"]["events"]==7 and safe["analysis_plan"]["time_range"]==[
        dt.astimezone().isoformat() for dt in v2.GOLD["d7"]]
    monkeypatch.setattr("validation.dialogue_double.completion",v2.double_response)
    retry=ask("더 쉽게 설명해줘.")["answer"]
    frozen=ask("같은 근거로 쉽게 설명해줘.",rephrase=failed["id"])["answer"]
    for ans in (retry,frozen):
        assert ans["delivery"]=="model" and ans["period"]==safe["period"]
        assert ans["analysis_plan"]["requested_metrics"]==safe["analysis_plan"]["requested_metrics"]
        assert ans["observations"]==safe["observations"]
        assert ans["fact_catalog"][0]==safe["fact_catalog"][0]
    assert packets[1]["history"][-1]["answer"]==""
    assert unsafe not in str((packets,failed,retry,frozen))
    assert c.get(API+"/mode").json()["method"]=="openai"
    assert frozen["analysis_plan"]["source"]=="snapshot"


def test_partial_reject_does_not_become_a_model_success_or_history(cloud,monkeypatch):
    ask,packets,_=cloud
    def mixed(p):
        data=v2.double_response(p)
        data["claims"].append(dict(data["claims"][0],kind="education",phrase="탈취가 확정됐습니다."))
        return data
    monkeypatch.setattr("validation.dialogue_double.completion",mixed)
    job=ask("인증 실패 건수가 궁금해.")
    assert job["answer"]["delivery"]=="partial" and job["answer"]["rejected_claims"]==1
    assert "3건" in job["answer"]["text"]
    monkeypatch.setattr("validation.dialogue_double.completion",v2.double_response)
    ask("방금 내용을 쉽게 다시 설명해줘.")
    assert "탈취" not in str((job,packets)) and len(packets)==2


def test_non_period_prompt_does_not_import_lab_labels(monkeypatch):
    import asyncio
    from controller import grounded_answer as writer
    from fastapi import HTTPException
    messages=[]
    async def fake(model,payload,schema,instructions,**kwargs):
        messages.append(instructions)
        return schema(text="평가 A의 결과입니다.",limitation="자료에 한정됩니다.",
                      references=payload["references"],basis=list(payload["facts"]))
    monkeypatch.setattr(writer,"run_structured",fake)
    with pytest.raises(HTTPException) as err:
        asyncio.run(writer.explain("sdk-double","관측 요약",{"get_monitor_health":"등록된 출처"},[]))
    assert err.value.detail=="UNVERIFIED_ANSWER"
    assert "평가 A" not in messages[0] and "교차 조회" not in messages[0]
    assert "평가 A" in writer.WORKSPACE_INSTRUCTIONS


def test_rate_limit_preserves_server_result_and_mode_without_retry(cloud):
    ask,packets,c=cloud
    job=ask("한도 오류")
    assert job["status"]=="failed" and job["error"]=="OPENAI_LIMIT"
    assert job["verified_observation"]["delivery"]=="api_error"
    assert len(packets)==job["usage"]["requests"]==1
    assert c.get(API+"/mode").json()["method"]=="openai"


def test_single_quick_budget_with_intercepted_sdk(tmp_path,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from decimal import Decimal
    import httpx
    from validation import rc1_benchmark as runner
    from validation.dialogue_double import intercept
    seen=[]
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",intercept(seen))
    monkeypatch.setattr("validation.dialogue_double.completion",v2.double_response)
    budget=runner.Ceiling(40,500000,Decimal("0.50"))
    name="gpt-5.4-mini"
    assert runner.preview("quick",[name],budget)["expected_usd"]==0.057
    options=SimpleNamespace(size="quick",mode="live",output=tmp_path/"fake")
    # Fake credentials and a transport stub, even for the live budget path.
    assert asyncio.run(runner.run(options,[v2.DesktopModel(name,lambda:"synthetic-no-network")],budget))==0
    report=json.loads((options.output/(name+"-review.json")).read_text(encoding="utf8"))
    d=report["statistics"]["delivery"]
    assert d["generated"]==d["validated"]==19 and d["held"]==1
    assert d["http_success"]==len(seen)==budget.requests==20
    assert 0<budget.reserved_tokens<=500000 and 0<budget.reserved_usd<=Decimal("0.50")
    assert d["writer_checks"]["numeric"]==[19,19] and d["writer_checks"]["follow"]==[4,4]
    assert d["partial"]==0 and d["validation_rejections"]==0
    print("SDK double reservation",budget.public())
