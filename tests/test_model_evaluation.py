"""End-to-end budget tests use the real SDK with only a local transport double."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from controller.log_investigation import DesktopModel
from validation import rc1_benchmark as bench
from validation.dialogue_double import intercept


def test_sizes_keep_original_ids_and_thread_prefixes():
    for size, total in bench.SIZES.items():
        seen = set()
        for suite, groups, _, numbers in bench.suites(size):
            bank = bench.rc.GROUPS if suite == "rc1" else bench.v2.GROUPS
            for key, examples in groups.items():
                for pos, example in zip(numbers[key], examples, strict=True):
                    assert bank[key][pos-1] is example
                    if example.thread:
                        assert all((suite, key, j) in seen for j, earlier in enumerate(bank[key][:pos-1], 1)
                                   if example.thread == earlier.thread)
                    seen.add((suite, key, pos))
        assert len(seen) == total
    assert [len(g) for _, groups, _, _ in bench.suites("quick") for g in groups.values()] == [3,3,3,3,3,2,1,2]


def test_preview_never_opens_credentials_or_transport(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected API or profile read")
    monkeypatch.setattr("scripts.desktop_openai.load_model", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    args = "--mode live --size quick --model gpt-4.1-mini --compare gpt-5.4-mini --max-calls 80 --max-tokens 1000000 --max-usd 1".split()
    assert bench.main(args + ["--preview"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["questions_per_model"],plan["max_requests"],plan["expected_usd"]) == (20,80,0.0826)
    for invalid in ([], ["--preview","--allow-paid"], ["--preview","--max-usd","NaN"],
                    ["--preview","--max-tokens","0"], ["--preview","--compare","gpt-4.1-mini"]):
        with pytest.raises(SystemExit):
            bench.main(args + invalid)


@pytest.fixture
def simulated(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_CUSTOM_HEADERS", raising=False)
    seen = []
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercept(seen))
    monkeypatch.setattr("validation.dialogue_double.completion", bench.v2.double_response)
    models = [DesktopModel(n, lambda:"synthetic-no-network") for n in bench.RATES]
    options = SimpleNamespace(output=tmp_path/"review", mode="live", size="quick")

    def invoke(budget):
        code = asyncio.run(bench.run(options, models, budget))
        trials = [json.loads(p.read_text("utf-8")) for p in sorted(options.output.glob("*-review.json"))]
        return code, trials, seen
    return invoke


def test_identical_evidence_and_distinct_billing_with_fake_usage(simulated):
    ceiling = bench.Ceiling(80, 1_000_000, Decimal(1))
    code, (first, other), requests = simulated(ceiling)
    assert code == 0
    assert len(requests) == ceiling.requests == first["requests"]+other["requests"]
    assert all(s not in str(requests) for s in ("TRAIN_PRIVATE","PRIVATE_ACTOR","PRIVATE_DEVICE","inc_00","alr_00"))
    assert first["dataset"] == other["dataset"]
    assert [r["model_question"] for r in first["results"] if r["author"] == "live"] == [
        body["question"] for body in requests[:first["requests"]] if "facts" in body]
    assert all(r["model_question"] is None for r in first["results"] if r["status"] == "held")
    for a, b in zip(first["results"], other["results"], strict=True):
        for key in ("id","question","expected","observations","evidence"):
            assert a[key] == b[key]
    for trial in first, other:
        assert trial["passed"] == trial["planned"] == 20 and trial["complete"]
        assert not trial["full_pass"] and trial["checks"]["follow"] == [4,4]
        stats = trial["statistics"]
        assert stats["model_answers"] == 19
        assert stats["total_tokens"] == trial["requests"] * 2
        assert stats["mean_usd"] == pytest.approx(stats["estimated_usd"]/20,abs=1e-9)
        assert stats["duplicate_rate"] > 0
    assert first["statistics"]["estimated_usd"] < other["statistics"]["estimated_usd"]


@pytest.mark.parametrize("limits,reason", [
    ((2, 50000, "1"), "REQUEST_HEADROOM"),
    ((80, 1, "1"), "TOKEN_LIMIT"),
    ((80, 50000, "0.000001"), "USD_LIMIT"),
])
def test_no_retry_or_second_model_on_limit(simulated, limits, reason):
    budget = bench.Ceiling(*limits[:2], Decimal(limits[2]))
    code, (partial,), requests = simulated(budget)
    assert code == 1 and partial["stop_reason"] == reason
    assert not partial["complete"] and not partial["full_pass"]
    assert len(requests) == budget.requests == (1 if reason == "REQUEST_HEADROOM" else 0)


@pytest.mark.parametrize("cancel", [True,False])
def test_interruption_or_provider_error_preserves_completed_prefix(simulated, monkeypatch, cancel):
    calls = []
    async def fail(self, request):
        if not calls:
            return await intercept(calls)(self,request)
        if cancel:
            raise asyncio.CancelledError
        return httpx.Response(429, json={"error":{"message":"PRIVATE_DETAIL"}})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fail)
    budget = bench.Ceiling(80, 1000000, Decimal("1"))
    code, (partial,), _ = simulated(budget)
    assert code == (130 if cancel else 1)
    assert partial["stop_reason"] == ("CANCELLED" if cancel else "JOB_FAILED")
    assert partial["passed"] == 1 and not partial["complete"]
    assert partial["budget"]["requests"] == 2 and "PRIVATE_DETAIL" not in str(partial)
    if not cancel:
        assert partial["statistics"]["estimated_usd"] is None
        assert partial["statistics"]["failure_ids"] == ["v2/일반-07"]
