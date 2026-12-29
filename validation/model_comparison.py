"""Same archived data for each model. No live request by default, no model-generated grading."""
import argparse
import asyncio
import json
import math
import os
import re
from pathlib import Path
import statistics
import tempfile
import time
from unittest.mock import patch

import httpx

from controller import assessment_reader, code_review, model_catalog
from controller.agent_tools import Sources
from controller.dialogue_api import Dialogues
from controller.integrated import Selection
from controller.log_investigation import DesktopModel, Question
from controller.orchestrator import Job, Scope
from controller.repository import Repository
from controller.offline_logs import ROOT, analyze
from validation.agent_quality import PROMPTS, scripted
from validation.dialogue_double import intercept

ARCHIVE = ROOT.parent / "reports/agent_live_20261228/quality.json"
D, E, C, L, R = ("get_assessment_detail", "get_assessment_evidence", "compare_assessments",
                 "correlate_saved_observations", "get_security_review_summary")
# These expectations are independent of the app's read planner.
ORIGINAL = [(q, expected, form) for q, expected, form in zip(
    PROMPTS, [[D], [D], [D], [D], [D], [E], [D], [C, E], [E], [D, L]],
    ["prose"] * 3 + ["sentence", "table"] + ["prose"] * 5, strict=True)]
NEW = [
    ("이번 모의훈련 결과를 종합적으로 평가해줘.", [D, L], "prose"),
    ("방어 로그에서도 해당 사건이 관측됐어?", [L], "prose"),
    ("수정 전후 어떤 보안 통제가 개선됐어?", [C, E], "prose"),
    ("현재 분석에서 빠진 증거가 있어?", [E], "prose"),
    ("코드 검토 결과와 평가 결과를 같이 설명해줘.", [D, R], "prose"),
    ("평가와 방어 로그의 연관 근거를 표로 정리해줘.", [L, E], "table"),
]


def fraction(n, d):
    return round(n / d, 4) if d else None


def flagged_claims(answer):
    """Count review candidates by sentence, not confirmed hallucinations or risk severity."""
    clauses = re.split(r"[.!?。\n]+", answer.get("hypothesis", ""))
    return sum(bool(re.search(r"안전|견고|증명.{0,10}(?:요구|필요|제시|없으면|인증 수단)|"
                              r"인증 (?:메커니즘|확립)|내부.{0,12}(?:처리|구현|검사)|정책 변경으로|원인은", s))
               for s in clauses)


def metrics(rows):
    return dict(tasks=len(rows), request_success=fraction(sum(r["ok"] for r in rows),
                sum(r["requests"] for r in rows)), completion=fraction(sum(r["status"] == "done"
                for r in rows), len(rows)), citation_accuracy=fraction(sum(r["cited"] for r in rows),
                sum(r["expected"] for r in rows)), required_read_rate=fraction(sum(r["read"] for r in rows),
                sum(r["expected"] for r in rows)), flagged_answers=sum(r["flagged"] for r in rows),
                unsupported_claim_candidates=sum(r["claim_candidates"] for r in rows),
                citation_precision=fraction(sum(r["valid_citations"] for r in rows),
                                            sum(r["citations"] for r in rows)),
                format_rate=fraction(sum(r["formatted"] for r in rows), len(rows)),
                median_ms=statistics.median(r["ms"] for r in rows) if rows else None)


class Meter:
    """Reserve a conservative upper bound before each paid HTTP attempt, including errors."""
    def __init__(self, prices, limit, calls):
        self.prices, self.limit, self.calls = prices, limit, calls
        self.reserved = self.spent = self.total = 0
        self.ok = 0

    def reserve(self, model, output):
        ip, op = self.prices[model]
        worst = (16000 * ip + output * op) / 1e6
        if self.total >= self.calls or self.reserved + worst > self.limit:
            raise ValueError("comparison budget exhausted")
        self.reserved += worst
        self.total += 1

    def wrapper(self, transport):
        async def send(client, request):
            if (str(request.url) != "https://api.openai.com/v1/responses"
                    or request.method != "POST" or len(request.content) > 16000):
                raise ValueError("unexpected endpoint or size")
            data = json.loads(request.content)
            if data["store"] or data["tools"] or data["max_output_tokens"] not in (192, 720):
                raise ValueError("unexpected request")
            self.reserve(data["model"], data["max_output_tokens"])
            response = await transport(client, request)
            self.ok += int(response.is_success)
            return response
        return send


def recorded(row):
    # Replay the published answer. The original nonces and prompts were deliberately discarded.
    def respond(payload):
        if "available" in payload:
            if payload["results"]:
                return dict(done=True, tools=[])
            names = [s["name"] for s in row["live_reads"] if s["origin"] == "model"]
            return dict(tools=names, review_after=C in names)
        answer = row["live_answer"]
        return dict(text=answer["text"], rows=[dict(label=a, explanation=b) for a, b in answer["rows"]],
                    limitation=answer["limitation"], references=payload["references"], basis=answer["selected"])
    return respond


def independent(payload):
    if "available" in payload:
        # Deliberately omit complementary reads. Test the server, not a scripted perfect planner.
        if payload["results"]:
            return dict(done=True, tools=[])
        index = next(i for i, c in enumerate(NEW) if c[0] == payload["question"])
        return dict(tools=[[D, L, C, E, R, L][index]], review_after=False)
    return dict(text="선택 자료의 관측을 대조했습니다.", limitation="제공된 기록에 한정됩니다.",
                rows=[dict(label="근거", explanation="선택한 기록"), dict(label="범위", explanation="실습 자료")],
                references=payload["references"], basis=list(payload["facts"]))


async def evaluate(folder, name, mode, group, cases, meter=None):
    repo = Repository(folder / "study.db")
    live = mode == "live"
    model = name if live else DesktopModel("sdk-double", lambda: "test-no-network")
    service = Dialogues(repo, model, folder, 3600)
    keys = [next(i["run"] for i in assessment_reader.catalogue(folder) if label in i["label"])
            for label in ("cookie-vulnerable-function-normal", "cookie-fixed-function-normal")]
    sample = analyze(repo, "training", ROOT / "samples/linked.jsonl", "linked")
    scope = Scope(selection=Selection(workspace=True, runs=keys, analysis=sample["analysis_id"]))
    review = code_review.sample() if group == "independent" else None
    archive = json.loads(ARCHIVE.read_text("utf-8"))["rows"]
    rows, history = [], []
    for n, (question, required, form) in enumerate(cases):
        sent = []
        job = Job(scope, Question(method="openai", question=question))
        sources = Sources(service, "training", scope.selection, review)
        before = time.perf_counter()
        if live:
            count, ok = meter.total, meter.ok
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request",
                              meter.wrapper(httpx.AsyncHTTPTransport.handle_async_request)):
                await job.run(sources, model, history)
            requests, successful = meter.total-count, meter.ok-ok
        else:
            double = recorded(archive[n]) if mode == "replay" else scripted if group == "original" else independent
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", intercept(sent)), \
                    patch("validation.dialogue_double.completion", double):
                await job.run(sources, model, history)
            requests, successful = len(sent), len(sent)
        elapsed = round((time.perf_counter()-before)*1000)
        reads = {s["name"] for s in job.steps if s["status"] == "done"}
        answer = job.answer or {}
        cited = set(answer.get("selected", [])) if job.status == "done" else set()
        cost = None
        if live:
            ip, op = meter.prices[name]
            cost = (ip*job.usage["input_tokens"] + op*job.usage["output_tokens"])/1e6
            meter.spent += cost
        rows.append(dict(question=question, expected=len(required), required=required, status=job.status,
                         error=job.error, requests=requests, ok=successful, ms=elapsed,
                         selected=[(s["name"], s["origin"]) for s in job.steps],
                         read=len(set(required) & reads), cited=len(set(required) & reads & cited),
                         claim_candidates=flagged_claims(answer), citations=len(cited),
                         valid_citations=len(cited & reads),
                         formatted=job.status == "done" and answer.get("format") == form,
                         flagged=bool(answer.get("hypothesis")) or job.error == "UNVERIFIED_ANSWER",
                         tokens=job.usage if live else None, estimated_usd=cost))
        if job.status == "done":
            history.append(job)
        if live and (requests != job.usage["requests"] or not requests or meter.total >= meter.calls):
            break
    return dict(model=name, mode=mode, group=group, complete_sample=len(rows) == len(cases),
                results=rows, metrics=metrics(rows))


async def study(args):
    groups = []
    meter = None
    if args.live:
        if not (args.approve_paid and args.prices and os.getenv("OPENAI_API_KEY")
                and os.getenv("OPENAI_MODEL") and args.max_calls and args.max_calls > 0
                and args.max_usd and math.isfinite(args.max_usd) and args.max_usd > 0):
            raise ValueError("explicit approval, server key/model, prices, dollar and call limits required")
        prices = json.loads(args.prices.read_text("utf-8-sig"))
        if not prices or any(not model_catalog.NAME.fullmatch(m) or len(p) != 2 or
                             not all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in p)
                             for m, p in prices.items()):
            raise ValueError("prices must be positive USD per million input and output tokens")
        names = await model_catalog.available(os.environ["OPENAI_MODEL"], prices)
        if set(names) != set(prices):
            raise ValueError("not all selected models are available")
        # Do not start a later model with only a fraction of the evaluation budget.
        tasks = len(ORIGINAL) + len(NEW)
        worst_cost = sum(tasks*(64000*ip + (3*192+720)*op)/1e6 for ip, op in prices.values())
        if args.max_calls < tasks*4*len(prices) or args.max_usd < worst_cost:
            raise ValueError("limits cannot cover the same worst-case workload for all models")
        meter = Meter(prices, args.max_usd, args.max_calls)
        configs = [(m, "live") for m in names]
    else:
        configs = [("gpt-4.1-mini", "replay"), ("sdk-double", "double")]
    for name, mode in configs:
        for group, cases in [("original", ORIGINAL), ("independent", NEW)]:
            if group == "independent" and mode == "replay":
                continue
            with tempfile.TemporaryDirectory() as directory:
                groups.append(await evaluate(Path(directory), name, mode, group, cases, meter))
    return dict(groups=groups, paid_requests=meter.total if meter else 0,
                estimated_usd=meter.spent if meter else None, reserved_usd=meter.reserved if meter else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true")
    p.add_argument("--approve-paid", action="store_true")
    p.add_argument("--max-usd", type=float)
    p.add_argument("--max-calls", type=int)
    p.add_argument("--prices", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.output and args.output.exists():
        p.error("choose a new output file")
    report = asyncio.run(study(args))
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")
    for group in report["groups"]:
        print(group["mode"], group["group"], group["model"], group["metrics"])
    print("paid requests", report["paid_requests"], "estimated USD", report["estimated_usd"])


if __name__ == "__main__":
    main()
