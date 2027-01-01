"""Offline regressions from the Quick run. Only synthetic SDK replies."""
import asyncio
import json

import httpx
import pytest

from controller.log_investigation import DesktopModel
from controller.network import intent
from validation import v2_benchmark as v2
from validation.dialogue_double import intercept


def run(tmp_path, monkeypatch, text, group="일반", number=1):
    packets = []
    def answer(payload):
        return dict(text=text, limitation="실습 범위입니다.",
                    basis=list(payload["facts"]), references=payload["references"])

    async def fake(transport, request):
        packets.append(json.loads(request.content))
        return await intercept([])(transport, request)

    monkeypatch.setattr("validation.dialogue_double.completion", answer)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    model = DesktopModel("gpt-4.1-mini", lambda: "synthetic-no-network")
    results = asyncio.run(v2.evaluate(tmp_path, "live", model, 2,
        groups={group: [v2.GROUPS[group][number-1]]}))
    return results["results"][0], packets


@pytest.mark.parametrize("sentence", [
    "합성 자료의 사건 순서는 근거 카드에서 확인할 수 있습니다.",
    "합성 자료에서 관측된 사건입니다.",
    "이것만으로 탈취가 확정되었다고는 말할 수 없습니다.",
])
def test_korean_case_noun_and_explicit_uncertainty(tmp_path, monkeypatch, sentence):
    row, packets = run(tmp_path, monkeypatch, sentence)
    assert len(packets) == 1
    assert row["status"] == "done" and row["text"] == sentence


@pytest.mark.parametrize("sentence", [
    "인증 실패 사 건입니다.", "인증 실패 십사건을 확인했습니다.", "로그는 4건입니다.",
    "계정 탈취가 확정되었습니다.", "탈취가 확정되었다고는 말할 수 없습니다. 침해가 확정됐습니다.",
    "평가 A는 인증 로그이고 평가 B는 경보입니다.",
    "실패가 있을 때마다 경보가 생성됩니다.",
    "인증 실패 발생 시 즉각적인 경보가 생성되는 사건입니다.",
])
def test_rejected_output_is_charged_but_never_published(tmp_path, monkeypatch, sentence):
    row, packets = run(tmp_path, monkeypatch, sentence)
    assert len(packets) == 1 and row["status"] == "failed"
    assert row["error"] == "UNVERIFIED_ANSWER" and not row["passed"]
    assert not row["text"] and not row["rows"] and row["author"] != "live"
    assert row["total_tokens"] == 2 and row["cost"] == pytest.approx(0.000002)
    assert row["checks"]["intent"] is None and row["checks"]["state"] is False


@pytest.mark.parametrize("table", [True, False])
def test_incident_schema_directs_quantities_to_cards(tmp_path, monkeypatch, table):
    _, packets = run(tmp_path, monkeypatch, "합성 자료입니다.", "통계", 6 if table else 1)
    sent = packets[-1]
    assert "평가 A" not in sent["instructions"] and "교차 조회" not in sent["instructions"]
    schema = sent["text"]["format"]["schema"]
    fields = schema["properties"]
    assert fields["limitation"]["pattern"] == "^[^0-9]+$"
    if table:
        cells = schema["$defs"]["IncidentCell"]["properties"]
        assert all(cells[k]["pattern"] == "^[^0-9]+$" for k in ("label","explanation"))
    else:
        assert fields["text"]["pattern"] == "^[^0-9]+$"


def test_missing_followup_cannot_silently_switch_to_today(tmp_path, monkeypatch):
    row, packets = run(tmp_path, monkeypatch, "관측했습니다.", "대화", 9)
    assert row["status"] == "held" and not packets
    prior = intent.infer("최근 일주일 수집 상태를 설명해줘.").model_dump()
    follow = intent.infer("방금 내용을 더 쉽게 설명해줘.", prior)
    assert follow.follow_up_context and not follow.clarification_required
    assert follow.requested_metrics == ["collection"]
