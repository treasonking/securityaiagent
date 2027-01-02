"""Optional live comparison. Run one or two models on *only* the two fixed synthetic suites."""
import argparse
import asyncio
import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from statistics import mean, median
import tempfile

from controller.network.usage import RATES, CHECKED
from controller.log_investigation import DesktopModel, generation_budget
from validation import v2_benchmark as v2, rc1_questions as rc


@dataclass
class Ceiling:
    calls: int
    tokens: int
    dollars: Decimal
    requests: int = 0
    reserved_tokens: int = 0
    reserved_usd: Decimal = Decimal(0)
    stopped: bool = False
    reason: str | None = None

    def reserve(self, request):
        # Budget the serialized UTF-8 bytes, protocol headroom and full output before dispatch.
        # Keep reservations on failures and never spend refunds within the same evaluation.
        payload=json.loads(request.content)
        name=payload.get("model")
        limit=payload.get("max_output_tokens")
        if self.stopped or name not in RATES or limit not in (240,720) or payload.get("tools")!=[]:
            self.stopped=True
            self.reason = self.reason or "INVALID_REQUEST"
            raise ValueError("Unexpected benchmark request")
        inp=len(request.content)+2048
        price_in,price_out=map(lambda v:Decimal(str(v)),RATES[name])
        cost=(price_in*inp+price_out*limit)/1_000_000
        if (self.requests+1>self.calls or self.reserved_tokens+inp+limit>self.tokens
                or self.reserved_usd+cost>self.dollars):
            self.stopped=True
            self.reason = ("REQUEST_LIMIT" if self.requests+1>self.calls else
                           "TOKEN_LIMIT" if self.reserved_tokens+inp+limit>self.tokens else "USD_LIMIT")
            raise ValueError("Benchmark budget exhausted")
        self.requests+=1
        self.reserved_tokens+=inp+limit
        self.reserved_usd+=cost

    def public(self):
        return dict(max_requests=self.calls,max_reserved_tokens=self.tokens,max_usd=str(self.dollars),
                    requests=self.requests,reserved_tokens=self.reserved_tokens,
                    reserved_usd=str(self.reserved_usd),price_date=CHECKED,stopped=self.stopped)


def rc_score(ex,job,ids):
    key=ex.period
    if key in rc.DAYS:
        start,end=rc.DAYS[key]
        dates=(datetime(2026,12,start),datetime(2026,12,end))
    elif key in rc.ROLLING:
        hours,other=rc.ROLLING[key]
        dates=(v2.END-timedelta(hours=hours),v2.END)
    else:
        dates=None
    checks=v2.score(ex,job,ids,expected_dates=dates)
    a=job.answer or {}
    plan=a.get("analysis_plan",{})
    if key in rc.ROLLING and job.status=="done":
        checks["time"] &= plan.get("comparison_range")==[
            dt.astimezone().isoformat(timespec="seconds") for dt in (v2.END-timedelta(hours=other),v2.END)]
        data=a.get("observations",{})
        for i,field in enumerate(("alerts","failures","events")):
            expected=[rc.TOTALS[n][i] for n in (hours,other)]
            checks["numeric"] &= [data.get(field),data.get("previous_"+field)]==expected
            checks["numeric"] &= data.get("per_day",{}).get(field)==[
                round(rc.TOTALS[n][i]*24/n,4) for n in (hours,other)]
        if job.prompt.method=="records":
            checks["form"] &= "일평균" in str(a.get("rows") or a.get("text"))
    if ex.thread and key!="unknown":
        series=[e for group in rc.GROUPS.values() for e in group if e.thread==ex.thread]
        checks["follow"]=bool(plan.get("follow_up_context")) if ex!=series[0] else None
    if ex.case:
        checks["grounding"] &= a.get("case_id")==ids[ex.case]
    if ex.metric=="incidents" and not ex.case and ex.state=="done":
        ordered=[r["id"] for r in a.get("incidents",[])]
        expected=("A" if ex.intent=="priority" else "BAC" if key=="d7" else
                  "AB" if ex.form=="chronology" else "BA")
        checks["grounding"] &= ordered==[ids[x] for x in expected]
    return checks


def delivery_stats(rows):
    def rate(n,d):
        return round(n/d,6) if d else None

    total=len(rows)
    sent=sum(r["requests"] for r in rows)
    ok=sum(r.get("api_success",0) for r in rows)
    generated=sum(r.get("generated",0) for r in rows)
    full=sum(r.get("delivery")=="model" for r in rows)
    partial=sum(r.get("delivery")=="partial" for r in rows)
    server=sum(r.get("delivery") in ("server","api_error") for r in rows)
    # Keep denominators for the displayed writer answers distinct from
    # server/held rows (which still count in the existing product score).
    delivered=[r for r in rows if r.get("delivery") in ("model","partial")]
    writer_checks={key:[sum(r["checks"][key] is True for r in delivered),
                        sum(r["checks"][key] is not None for r in delivered)]
                   for key in ("numeric","grounding","follow","claims")}
    return dict(writer_checks=writer_checks, http_success=ok, http_success_rate=rate(ok,sent),
                generated=generated, validated=full, validation_rate=rate(full,generated),
                partial=partial, partial_rate=rate(partial,generated),
                server_only=server, server_rate=rate(server,total),
                held=sum(r["status"]=="held" for r in rows),
                validation_rejections=sum(bool(r.get("verification_rejected")) for r in rows),
                discarded_claims=sum(r.get("rejected_claims",0) for r in rows),
                # A rejected reference does not prove a real-world hallucination.
                unsupported_claim_review=[r["id"] for r in rows if
                    r.get("verification_rejected") or r.get("rejected_claims") or r["checks"]["claims"] is False])


def statistics(result):
    rows=result["results"]
    times=sorted(r["elapsed_ms"] for r in rows)
    bodies=[" ".join((r["text"] or str(r["rows"])).split()) for r in rows if r["status"]=="done"]
    n=len(times)
    alerts=[r["checks"]["claims"] for r in rows if r["status"]=="done" and r["checks"]["claims"] is not None]
    measured=[r for r in rows if r["usage"] and r["usage"]["requests"]]
    cost_known=measured and all(r["cost"] is not None for r in measured)
    return dict(delivery=delivery_stats(rows), average_ms=round(mean(times),3) if n else None,
                p50_ms=result["median_ms"],p95_ms=times[(95*n+99)//100-1] if n else None,
                duplicate_bodies=len(bodies)-len(set(bodies)),completed=len(bodies),
                duplicate_rate=1-len(set(bodies))/len(bodies) if bodies else None,
                claim_flags=alerts.count(False),screened=len(alerts),
                claim_flag_rate=alerts.count(False)/len(alerts) if alerts else None,
                input_tokens=sum(r["usage"]["input_tokens"] for r in measured) if cost_known else None,
                output_tokens=sum(r["usage"]["output_tokens"] for r in measured) if cost_known else None,
                estimated_usd=round(sum(r["cost"] for r in measured),9) if cost_known else None,
                status_counts=dict(Counter(r["status"] for r in rows)))


SIZES = {"quick": 20, "standard": 50, "full": 150}
# 1-based indices in the original banks. Only complete prefixes of threads are used.
QUICK = {
    "v2": {"일반": (1, 7, 13), "기간": (1, 2, 17), "통계": (1, 6, 13),
           "사건": (1, 2, 3), "대화": (8, 9, 10), "설명": (2, 3), "자료 부족": (1,)},
    "rc1": {"전제": (1, 3)},
}


def suites(size):
    for suite, bank, grader in (("v2", v2.GROUPS, v2.score), ("rc1", rc.GROUPS, rc_score)):
        if size == "standard" and suite != "rc1":
            continue
        numbers = QUICK[suite] if size == "quick" else {
            group: list(range(1, len(items)+1)) for group, items in bank.items()}
        groups = {key: [bank[key][n-1] for n in indexes] for key, indexes in numbers.items()}
        yield suite, groups, grader, numbers


def preview(size, names, budget):
    """A planning scenario, not billed tokens. Do not touch a profile or contact the provider."""
    count = SIZES[size]
    # Assume one answer per question, 2k input + 300 output. Some jobs need
    # an additional planner; held questions can have no model request at all.
    forecast = {name: round(count*(2000*RATES[name][0]+300*RATES[name][1])/1e6, 8)
                for name in names}
    return dict(size=size, models=names, questions_per_model=count,
                max_requests=min(budget.calls, 2*count*len(names)),
                max_reserved_tokens=budget.tokens, max_estimated_usd=str(budget.dollars),
                expected_usd=round(sum(forecast.values()), 8), by_model_usd=forecast,
                scenario="one response per question, 2000 input + 300 output tokens",
                price_date=CHECKED, usd_per_million={n: RATES[n] for n in names},
                stop="shared call/token/USD limit, insufficient headroom for 2 calls, "
                     "provider or validation failure, Ctrl+C; no automatic retries")


def review_result(mode, name, size, rows, budget, reason):
    manifest = [(suite, group, index, vars(ex))
                for suite, groups, _, numbers in suites(size)
                for group, examples in groups.items()
                for index, ex in zip(numbers[group], examples)]
    # Include fixture, local clock and offset so different timezones are not silently paired.
    fixture = (manifest, v2.NOW.astimezone().isoformat(), v2.CASES, v2.SAMPLES)
    digest = hashlib.sha256(json.dumps(fixture, default=str, sort_keys=True).encode()).hexdigest()
    complete = (len(rows) == len(manifest) == SIZES[size] and not reason and
                all(r["status"] in ("done","held") for r in rows))
    result = dict(version=3, size=size, mode=mode, model=name, dataset=digest,
                  planned=SIZES[size], processed=len(rows), complete=complete,
                  stop_reason=reason, passed=sum(r["passed"] for r in rows),
                  budget=budget.public() if budget else None, price_date=CHECKED,
                  requests=sum(r["requests"] for r in rows), checks=v2.aggregate(rows),
                  median_ms=median(r["elapsed_ms"] for r in rows) if rows else None,
                  results=rows)
    stats = statistics(result)
    cost = stats["estimated_usd"]
    stats.update(total_tokens=stats["input_tokens"]+stats["output_tokens"] if cost is not None else None,
                 mean_usd=round(cost/len(rows), 9) if cost is not None and rows else None,
                 model_answers=sum(r["author"]=="live" for r in rows),
                 failure_ids=[r["id"] for r in rows if not r["passed"]],
                 misinterpreted_ids=[r["id"] for r in rows if r["plan"] and
                                     any(r["checks"][k] is False for k in ("intent","time","follow"))],
                 rates={k: round(a/b, 6) if b else None for k,(a,b) in result["checks"].items()})
    result["statistics"] = stats
    result["full_pass"] = complete and size == "full" and result["passed"] == SIZES["full"]
    return result


def write_new(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)


async def run(options, models, budget):
    folder = options.output
    folder.mkdir(parents=True, exist_ok=False)
    ok = True
    for model in models:
        name = getattr(model, "name", None)
        slug = name or options.mode
        rows = []
        reason = None
        token = generation_budget.set(budget)
        try:
            for suite, groups, grader, numbers in suites(options.size):
                if budget and budget.calls-budget.requests < 2:
                    reason = "REQUEST_HEADROOM"
                    break

                def record(row):
                    item = dict(row, suite=suite, id=suite+"/"+row["id"],
                                category="자료 부족·전제" if row["group"] in ("자료 부족","전제") else row["group"],
                                review=["설명 난이도와 자연스러움", "근거가 뒷받침하지 않는 추론", "질문에 직접 답했는지"])
                    rows.append(item)

                with tempfile.TemporaryDirectory() as temp:
                    result = await v2.evaluate(Path(temp), options.mode, model,
                        budget.calls-budget.requests if budget else 0, groups=groups,
                        grader=grader, source_numbers=numbers, on_result=record)
                result.update(suite=suite, statistics=statistics(result),
                              budget=budget.public() if budget else None)
                # Keep the original suite files for existing V2/RC1 readers.
                write_new(folder/f"{slug}-{suite}.json", result)
                if budget and budget.stopped:
                    reason = budget.reason
                elif any(r["status"] == "failed" for r in result["results"]):
                    reason = "JOB_FAILED"
                elif len(result["results"]) != sum(map(len, groups.values())):
                    reason = "REQUEST_HEADROOM"
                if reason:
                    break
        except (KeyboardInterrupt, asyncio.CancelledError):
            reason = "CANCELLED"
        finally:
            generation_budget.reset(token)
            review = review_result(options.mode, name, options.size, rows, budget, reason or
                                   ("INTERRUPTED" if len(rows) != SIZES[options.size] else None))
            write_new(folder/f"{slug}-review.json", review)
        print(slug, options.mode, options.size, "graded", len(rows), "of", SIZES[options.size],
              "passed", review["passed"], "requests", review["requests"],
              "stop", reason or "-", "failures", review["statistics"]["failure_ids"])
        stats=review["statistics"]
        print(json.dumps(dict(delivery=stats["delivery"], numeric=review["checks"]["numeric"],
                              follow=review["checks"]["follow"], tokens=stats["total_tokens"],
                              estimated_usd=stats["estimated_usd"]),ensure_ascii=False))
        if reason:
            return 130 if reason == "CANCELLED" else 1
        ok = ok and review["complete"] and review["passed"] == SIZES[options.size]
    return int(not ok)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--size", choices=SIZES, default="full")
    p.add_argument("--mode", choices=("offline","double","live"), default="offline")
    p.add_argument("--model", choices=tuple(RATES))
    p.add_argument("--compare", choices=tuple(RATES))
    approval = p.add_mutually_exclusive_group()
    approval.add_argument("--preview", action="store_true")
    approval.add_argument("--allow-paid", action="store_true")
    p.add_argument("--max-calls", type=int)
    p.add_argument("--max-tokens", type=int)
    p.add_argument("--max-usd", type=Decimal)
    p.add_argument("--output", type=Path)
    o = p.parse_args(argv)
    if not o.preview and (not o.output or o.output.exists()):
        p.error("Choose a new output directory.")
    if o.compare and (not o.model or o.compare == o.model):
        p.error("Choose two distinct models.")
    budget = None
    names = [n for n in (o.model, o.compare) if n]
    models = [None]
    if o.mode == "live":
        if not (o.model and (o.preview or o.allow_paid) and o.max_calls and 2 <= o.max_calls <= 600
                and o.max_tokens and o.max_tokens > 0 and o.max_usd and o.max_usd.is_finite() and o.max_usd > 0):
            p.error("Live requires --preview or --allow-paid, a model, 2..600 calls, positive tokens and USD.")
        budget = Ceiling(o.max_calls, o.max_tokens, o.max_usd)
        plan = preview(o.size, names, budget)
        print(json.dumps(plan, indent=2), flush=True)
        if o.preview:
            return 0
        from scripts.desktop_openai import load_model
        from controller import model_catalog
        from fastapi import HTTPException
        config = load_model(Path.home()/".securityai"/"offline-logs")
        try:
            if not config or not set(names) <= set(asyncio.run(
                    model_catalog.available(config, model_catalog.configured(config)))):
                p.error("Model unavailable. Check the desktop profile and account catalog.")
        except HTTPException:
            p.error("Model discovery failed. No generation attempted.")
        models = [DesktopModel(n, config.read_key) for n in names]
    elif o.preview or o.allow_paid or any(v is not None for v in (o.max_calls,o.max_tokens,o.max_usd)):
        p.error("Cost and approval arguments require --mode live.")
    elif o.mode == "double":
        models = [DesktopModel(n, lambda: "synthetic-no-network") for n in names or ["sdk-double"]]
    elif names:
        p.error("Offline has no model.")
    return asyncio.run(run(o, models, budget))


if __name__ == "__main__":
    raise SystemExit(main())
