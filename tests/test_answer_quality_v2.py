"""Contract checks on one frozen synthetic period, including the visible answer."""
from dataclasses import replace
import json
import re

import pytest

from controller.network import answer_engine as engine, explanation
from tests.test_evidence_grounded_answers import assistant, cloud, claim, compose, fact
from tests.test_dialogue import API
from tests.test_intelligence_v2 import start
from validation.answer_quality import QUESTIONS, korean_response


@pytest.mark.parametrize("external", [False, True], ids=["records", "intercepted-sdk"])
def test_same_evidence_ten_distinct_requests(cloud, monkeypatch, external):
    ask, packets, client = cloud
    monkeypatch.setattr("validation.dialogue_double.completion", korean_response)
    if not external:
        client.post(API+"/mode", json={"method": "records"}).raise_for_status()
    jobs = [ask(q) if external else start(client, q) for q in QUESTIONS]
    assert [j["status"] for j in jobs] == ["done"] * 10
    answers = [j["answer"] for j in jobs]
    assert len({a["period"] for a in answers}) == 1
    assert all(a["observations"]["events"] == 4 and a["observations"]["failures"] == 3 for a in answers)
    assert all(a["delivery"] == ("model" if external else "server") for a in answers)
    general, easy, expert, short, why, table, change, unknown, action, terms = [a["text"] for a in answers]
    assert all(n in general for n in ("4건", "3건", "2건", "경보"))
    assert "활동 기록" in easy and "통과하지 못한" in easy and "%" not in easy
    assert re.search(r"75(?:\.0)?%", expert) and "전체 로그" in expert and easy != expert
    assert len(short.splitlines()) == 3 and "본인" in short
    assert "비중" in why and ("신원" in why or "누가" in why)
    assert not table
    values = [v for _, v in answers[5]["rows"]]
    assert values[:2] == ["4건", "3건"]
    assert [v[11:16] for v in values if "T" in v] == ["11:50", "11:51", "11:52"]
    assert "4건" in change and "2건" in change and "+2건" in change
    assert "누가" in unknown and "알 수 없" in unknown
    assert "중요도" in action and ("대조" in action or "확인" in action)
    assert "신호" in terms and "검토" in terms and not re.search(r"\d", terms)
    assert len(set(a["text"] for a in answers)) == 10
    assert not packets or external
    if external:
        writers = [p for p in packets if "catalog" in p]
        assert len(writers) == 10 and writers[-1]["glossary"]
        assert writers[-1]["history"][-1]["answer"] == action
        assert client.get(API+"/mode").json()["method"] == "openai"
        assert all(len(json.dumps(p, ensure_ascii=False).encode()) <= 7000 for p in writers)
        assert "PRIVATE" not in str(writers) and "event/" not in str(writers)
        for a in answers:
            assert all(s["fact_id"] in {f["fact_id"] for f in a["fact_catalog"]} for s in a["sentences"])
            for unit in a["used_facts"]:
                assert re.fullmatch(engine.PHRASE_PATTERN, unit["phrase"])
        assert all(s["authored"] for s in answers[-1]["sentences"])
        assert "로그 수는 비교 구간보다 늘었습니다" in change
        assert expert.count("미만]") == 1
        assert easy.count("통과하지 못한") == 1


@pytest.mark.parametrize(("kind", "bad"), [
    ("education", "인증 실패는 다시 살펴볼 필요가 있다는 신호입니다."),
    ("education", "인증에 실패할 때마다 알림이 전송됩니다."),
    ("interpretation", "로그인이 실패하면 경보가 무조건 발생합니다."),
    ("unknown", "지난 일주일 내내 수집이 정상적으로 유지되었습니다."),
    ("recommendation", "먼저 원본 로그와 수집 시간을 비교해 보세요."),
    ("observation", "로그인 성공은 세 건입니다."),
    ("unknown", "이 기록만으로는 왜 인증에 실패했는지 알 수 없습니다. 침해입니다."),
    ("education", "인증 실패는 999건입니다."),
])
def test_one_bad_sentence_preserves_verified_sibling(kind, bad):
    f = fact()
    safe = "이 자료만으로는 계정 주인이 직접 시도했는지 확인할 수 없습니다."
    out = compose(f, [claim(f), claim(f, kind=kind, phrase=bad),
                      claim(f, kind="unknown", phrase=safe)], layout="three")
    assert out["delivery"] == "partial" and out["rejected_claims"] == 1
    assert safe in out["text"] and "3건" in out["text"] and bad not in str(out)
    assert [s["authored"] for s in out["sentences"]] == [False, True]


def test_synthetic_direction_uses_typed_calculation_only():
    f = replace(fact(), kind="calculation", metric="failures_change", observation_scope="change",
                label="인증 실패 증감", value=-2, source="logs")
    good = "인증 실패 건수는 비교 구간보다 줄었습니다."
    for phrase in ("인증 실패 건수는 비교 구간보다 늘었습니다.", "경보 수는 비교 구간보다 줄었습니다.", good):
        result = compose(f, [claim(f), claim(f, kind="interpretation", phrase=phrase)])
        assert (result["delivery"] == "model") == (phrase == good)
    assert explanation.relation(replace(f, metric="failure_share", value=50.0)) is None
    assert explanation.glossary("로그인 시각과 경보 시각") == ["alerts"]


def test_stale_words_and_rejected_sentences_never_become_context(cloud, monkeypatch):
    ask, packets, _ = cloud
    unsafe = "경보가 발생하므로 침입이 확실합니다."

    def mixed(p):
        result = korean_response(p)
        result["claims"].append(dict(result["claims"][0], kind="unknown", phrase=unsafe))
        return result

    monkeypatch.setattr("validation.dialogue_double.completion", mixed)
    first = ask("이 로그를 설명해줘.")["answer"]
    assert first["delivery"] == "partial" and "신호입니다" in first["text"]
    monkeypatch.setattr("validation.dialogue_double.completion", korean_response)
    next_answer = ask("방금 어려운 용어만 풀어줘.")["answer"]
    assert next_answer["delivery"] == "model" and "경보" in next_answer["text"]
    assert unsafe not in str((packets, first, next_answer))
    assert first["fact_catalog"][0]["fact_id"] == next_answer["fact_catalog"][0]["fact_id"]
    old = len(packets)
    other = ask("방금 설명에서 어려운 용어만 풀어줘.",
                sel=dict(workspace=True, period=dict(period="today", nature="actual")))
    assert other["status"] == "held" and len(packets) == old


def test_hypothesis_only_for_nonempty_relevant_metric():
    f = fact()
    sentence = "예를 들어, 계정 주인이 로그인을 다시 시도했을 수도 있어요."
    for item in (f, replace(f, value=0), replace(f, metric="events", source="logs")):
        result = compose(item, [claim(item), claim(item, kind="possibility", phrase=sentence)])
        assert (sentence in result["text"]) == (item == f)
        if item == f:
            assert "가능한 원인" in result["text"]
        else:
            assert result["delivery"] == "partial"
    denied = sentence.replace("했을 수도 있어요", "했습니다")
    assert denied not in compose(f, [claim(f), claim(f, kind="possibility", phrase=denied)])["text"]


def test_old_live_overview_and_repetition_have_the_right_measures(cloud):
    ask, packets, _ = cloud
    daily = ask("오늘 어떤 일이 있었어?")["answer"]
    assert {"alerts","events","failures","high"} <= {f["metric"] for f in daily["fact_catalog"]}
    repeated = ask("무슨 일이 반복되었어?")["answer"]
    primary = repeated["fact_catalog"][0]
    assert primary["metric"] == "repeated_types" and primary["value"] == 0
    assert "두 건 이상인 유형" in repeated["text"] and "0종" in repeated["text"]
    assert packets[-1]["required_first"] == primary["fact_id"]
