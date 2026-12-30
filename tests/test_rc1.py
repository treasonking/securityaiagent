from datetime import datetime
from decimal import Decimal
import httpx
from validation.rc1_benchmark import Ceiling
import pytest

from controller.network.periods import parse, Unclear
from tests.test_intelligence_v2 import sample, start, client, S

NOW=int(datetime(2026,12,30,12).timestamp())

def test_weekend_api(sample):
    j=start(sample[0],"지난 주말 경보를 정리해줘.",choice="question")
    assert [s[:10] for s in j["answer"]["analysis_plan"]["time_range"]]==["2026-12-26","2026-12-28"]

def test_unequal_api(sample):
    j=start(sample[0],"최근 7일과 30일 경보 비교",choice="question")
    plan=j["answer"]["analysis_plan"]
    a,b=map(datetime.fromisoformat,plan["comparison_range"])
    assert (b-a).days==30
    assert "일평균" in j["answer"]["text"]

def test_topic_api(sample):
    c=sample[0]
    prior=start(c,"최근 7일 인증 기록",choice="question")
    current=start(c,"이번 주제는 인증 실패야.",choice="question")
    assert current["answer"]["analysis_plan"]["time_range"]==prior["answer"]["analysis_plan"]["time_range"]


@pytest.mark.parametrize("q",["이번 주말","평일과 주말","7일 경보","24시간 전","월말","연말",
                              "2026년 2월 29일","최근 7일과 30일","최근 7일과 30일과 3일 비교"])
def test_hold(q):
    with pytest.raises(Unclear):
        parse(q,NOW)


def test_calendar_boundaries():
    def dates(q):
        return [datetime.fromtimestamp(n).strftime("%m%d") for n in parse(q,NOW).bounds]
    assert dates("지난 주말") == ["1226","1228","1219","1221"]
    assert dates("지난 평일") == ["1221","1226","1214","1219"]
    assert dates("지난 평일과 지난 주말 비교")==["1221","1226","1226","1228"]
    assert dates("오늘과 어제 비교")==["1230","1230","1229","1229"]
    assert dates("이번 주")==["1228","1230","1221","1223"]
    assert dates("3일 전")[:2]==["1227","1228"]
    assert dates("최근 3일")[:2]==["1227","1230"]
    assert dates("12월 7일")[:2]==["1207","1208"]
    assert dates("2024년 2월 29일")[:2]==["0229","0301"]
    assert parse("이번 주제는 인증 실패야",NOW) is None
    assert parse("오늘 24건",NOW)==parse("오늘",NOW)
    assert parse("최근 24시간",NOW).bounds[:2]==(NOW+1-86400,NOW+1)
    sunday=int(datetime(2026,12,27,12).timestamp())
    assert parse("이번 주말",sunday).bounds[:2]==(int(datetime(2026,12,26).timestamp()),sunday+1)


def test_incident_comparison(sample):
    c,t,a,b,old=sample
    assert start(c,"사건 전후 1분 비교",choice="question")["status"]=="held"
    start(c,"오늘 사건 목록")
    assert start(c,"앞에서 말한 두 번째 사건을 다시 보여줘.")["answer"]["case_id"]==a["id"]
    pair=start(c,"그 사건 전후 1분 비교",choice="question")["answer"]
    plan=pair["analysis_plan"]
    assert plan["selected_incident"]==a["id"]
    assert [int(datetime.fromisoformat(d).timestamp()) for d in plan["time_range"]+plan["comparison_range"]]==[
        a["last_at"]+1,a["last_at"]+61,a["first_at"]-60,a["first_at"]]
    assert "인과" in pair["text"] or "원인" in pair["text"]


def test_no_time_specific_data(sample):
    j=start(sample[0],"10월 1일 수집 로그가 있었니?",choice="question")
    assert j["status"]=="held" and j["steps"][0]["count"]==0


@pytest.mark.parametrize("calls,tokens,dollars",[(0,9999,1),(1,2000,1),(1,9999,0)])
def test_no_generation_beyond_limits(calls,tokens,dollars):
    ceiling=Ceiling(calls,tokens,Decimal(dollars))
    request=httpx.Request("POST","https://example.invalid",json=dict(model="gpt-4.1-mini",max_output_tokens=720,tools=[]))
    with pytest.raises(ValueError):
        ceiling.reserve(request)
    assert ceiling.stopped and ceiling.requests==0


def test_sdk_guard_before_transport(monkeypatch,tmp_path):
    import asyncio
    from validation import v2_benchmark as trial
    from validation.rc1_questions import GROUPS
    from controller.log_investigation import DesktopModel,generation_budget
    from validation.dialogue_double import intercept
    seen=[]
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",intercept(seen))
    monkeypatch.setattr("validation.dialogue_double.completion",trial.double_response)
    budget=Ceiling(1,100000,Decimal("1"))
    key=generation_budget.set(budget)
    try:
        result=asyncio.run(trial.evaluate(tmp_path,"live",DesktopModel("gpt-4.1-mini",lambda:"fake"),
                           6,groups={"limited":next(iter(GROUPS.values()))[:2]}))
    finally:
        generation_budget.reset(key)
    assert len(seen)==budget.requests==1 and budget.stopped
    assert result["results"][0]["status"]=="done" and result["results"][1]["status"]=="failed"
    assert 0<budget.reserved_usd<1 and 720<budget.reserved_tokens<100000


def test_distinguish_answers(sample):
    c=sample[0]
    answers=[start(c,q)["answer"] for q in ("무슨 일이 있었어?", "못 알아내는 부분도 짚어 줘.",
             "로그인 실패 기록과 관련된 한계를 정리해 줘.", "오늘 경보 현황을 상세하게 설명해 봐.",
             "오늘 로그가 한 건도 없었어?")]
    assert len({a["text"] for a in answers})==5
    assert all(a["observations"]==answers[0]["observations"] for a in answers)
