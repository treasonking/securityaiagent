"""Regression for the conflict between free prose and typed measurements in Quick."""
import json
import re

import pytest

from tests.test_live_quick_regression import run
from controller.network import answer_engine as engine


@pytest.mark.parametrize("table", [False, True])
def test_writer_wire_format_cannot_request_a_second_free_narrative(tmp_path, monkeypatch, table):
    _, requests = run(tmp_path, monkeypatch, "합성 자료입니다.", "통계", 6 if table else 1)
    request, = requests
    schema = request["text"]["format"]["schema"]
    fields = schema["properties"]
    assert fields["limitation"]["enum"] == ["."]
    if table:
        assert fields["rows"]["maxItems"] == 0
    else:
        assert fields["text"]["enum"] == ["."]
    assert fields["claims"]["minItems"] == 1
    payload = json.loads(request["input"][0]["content"])
    assert payload["required_first"] == payload["catalog"][0]["fact_id"]
    assert payload["required_comparison"] == payload["catalog"][1]["fact_id"]
    pattern = schema["$defs"]["Claim"]["properties"]["phrase"]["pattern"]
    for bad in ("현재 구간의 인증 실패는 3건입니다.", "실패 ３건", "실패 ৩건", "٤건",
                "①", "2026-12-17T09:50:00", "{fact}", "�"):
        assert not re.fullmatch(pattern, bad)
    for good in ("", "먼저 기록을 보면 {fact}입니다.", "쉽게 말해 {fact}이에요.", "로그인 기록과 세션 종료 시각"):
        assert re.fullmatch(pattern, good)
    # A pattern alone does not grant permission for a factual assertion.
    fact = engine.Fact("ref", "failures", 3, "건", ("start","end"), "auth", "redacted",
                       "synthetic", "current", "인증 실패", "observation")
    with pytest.raises(ValueError, match="unbound measurement"):
        engine.interpret(fact, engine.Claim(kind="observation", fact_id="ref", binding=fact.binding,
                                           voice="direct", phrase="항상 정상"))
