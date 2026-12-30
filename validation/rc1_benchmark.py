"""Optional live comparison. Run one or two models on *only* the two fixed synthetic suites."""
import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from statistics import mean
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

    def reserve(self, request):
        # Budget the serialized UTF-8 bytes, protocol headroom and full output before dispatch.
        # Keep reservations on failures and never spend refunds within the same evaluation.
        payload=json.loads(request.content)
        name=payload.get("model")
        limit=payload.get("max_output_tokens")
        if self.stopped or name not in RATES or limit not in (240,720) or payload.get("tools")!=[]:
            self.stopped=True
            raise ValueError("Unexpected benchmark request")
        inp=len(request.content)+2048
        price_in,price_out=map(lambda v:Decimal(str(v)),RATES[name])
        cost=(price_in*inp+price_out*limit)/1_000_000
        if (self.requests+1>self.calls or self.reserved_tokens+inp+limit>self.tokens
                or self.reserved_usd+cost>self.dollars):
            self.stopped=True
            raise ValueError("Benchmark budget exhausted")
        self.requests+=1
        self.reserved_tokens+=inp+limit
        self.reserved_usd+=cost

    def public(self):
        return dict(requests=self.requests,reserved_tokens=self.reserved_tokens,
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


def statistics(result):
    rows=result["results"]
    times=sorted(r["elapsed_ms"] for r in rows)
    bodies=[" ".join((r["text"] or str(r["rows"])).split()) for r in rows if r["status"]=="done"]
    n=len(times)
    alerts=[r["checks"]["claims"] for r in rows if r["checks"]["claims"] is not None]
    measured=[r for r in rows if r["usage"] and r["usage"]["requests"]]
    cost_known=measured and all(r["cost"] is not None for r in measured)
    return dict(average_ms=round(mean(times),3) if n else None,
                p50_ms=result["median_ms"],p95_ms=times[(95*n+99)//100-1] if n else None,
                duplicate_bodies=len(bodies)-len(set(bodies)),completed=len(bodies),
                duplicate_rate=1-len(set(bodies))/len(bodies) if bodies else None,
                claim_flags=alerts.count(False),screened=len(alerts),
                claim_flag_rate=alerts.count(False)/len(alerts) if alerts else None,
                input_tokens=sum(r["usage"]["input_tokens"] for r in measured) if cost_known else None,
                output_tokens=sum(r["usage"]["output_tokens"] for r in measured) if cost_known else None,
                estimated_usd=round(sum(r["cost"] for r in measured),9) if cost_known else None,
                status_counts=dict(Counter(r["status"] for r in rows)))


async def run(options,models,budget):
    folder=options.output
    folder.mkdir(parents=True,exist_ok=False)
    ok=True
    for model in models:
        for suite,groups,grader in (("rc1",rc.GROUPS,rc_score),("v2",v2.GROUPS,v2.score)):
            if budget and budget.calls-budget.requests<2:
                return 1
            with tempfile.TemporaryDirectory() as temp:
                token=generation_budget.set(budget)
                try:
                    result=await v2.evaluate(Path(temp),options.mode,model,
                         budget.calls-budget.requests if budget else 0,groups=groups,grader=grader)
                finally:
                    generation_budget.reset(token)
            result.update(suite=suite,statistics=statistics(result),budget=budget.public() if budget else None)
            slug=getattr(model,"name",options.mode)
            with (folder/f"{slug}-{suite}.json").open("x",encoding="utf-8",newline="\n") as f:
                json.dump(result,f,ensure_ascii=False,indent=2)
            print(slug,suite,result["passed"],len(result["results"]),result["requests"],result["checks"])
            for r in result["results"]:
                if not r["passed"]:
                    print(r["id"],[k for k,v in r["checks"].items() if v is False],r["error"])
            ok=ok and result["passed"]==sum(map(len,groups.values()))
            if budget and (budget.stopped or
                           any(r["status"]=="failed" for r in result["results"])):
                return 1
    return int(not ok)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=("offline","double","live"),default="offline")
    p.add_argument("--model",choices=tuple(RATES))
    p.add_argument("--compare",choices=tuple(RATES))
    p.add_argument("--allow-paid",action="store_true")
    p.add_argument("--max-calls",type=int)
    p.add_argument("--max-tokens",type=int)
    p.add_argument("--max-usd",type=Decimal)
    p.add_argument("--output",type=Path,required=True)
    o=p.parse_args()
    if o.output.exists():
        p.error("Choose a new output directory.")
    budget=None
    models=[None]
    if o.mode=="live":
        if not (o.allow_paid and o.model and o.compare!=o.model and o.max_calls and 2<=o.max_calls<=600
                and o.max_tokens and o.max_tokens>0 and o.max_usd and o.max_usd.is_finite() and o.max_usd>0):
            p.error("Live evaluation requires explicit opt-in, distinct models and positive call, token and USD limits.")
        from scripts.desktop_openai import load_model
        from controller import model_catalog
        config=load_model(Path.home()/".securityai"/"offline-logs")
        names=[n for n in (o.model,o.compare) if n]
        if not config or not set(names)<=set(asyncio.run(model_catalog.available(config,model_catalog.configured(config)))):
            p.error("Model unavailable")
        models=[DesktopModel(n,config.read_key) for n in names]
        budget=Ceiling(o.max_calls,o.max_tokens,o.max_usd)
    return asyncio.run(run(o,models,budget))


if __name__=="__main__":
    raise SystemExit(main())
