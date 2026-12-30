"""Read-only workspace. The caller supplies only existing IDs and an observation window."""
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from controller import assessment_reader as reader, observations, security_report
from controller import grounded_answer as llm
from controller.network.brief import Window


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: Literal[True]
    runs: list[Annotated[str, Field(pattern=reader.RUN_PATTERN)]] = Field(default_factory=list, max_length=2)
    analysis: str | None = Field(None, pattern=r"^log_[a-f0-9]{32}$")
    number: int = Field(1, ge=1, le=1000000)
    start: str | None = Field(None, max_length=40)
    end: str | None = Field(None, max_length=40)
    period: Window | None = None
    # A monitoring alert the operator opened in the UI.
    monitoring: str | None = Field(None, pattern=r"^alr_[a-f0-9]{16}$")


class Review(BaseModel):
    selection: Selection
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    format: Literal["md", "pdf", "html"]
    confirmed: Literal[True]
    model_config = ConfigDict(extra="forbid", strict=True)


def overview(repo, owner, reports):
    runs = reader.catalogue(reports)
    counts = Counter(r["verdict"] for r in runs)
    rows = repo.log_history(owner, 0, 6)
    for i in runs:
        i["comparable"] = [j["run"] for j in runs if i.get("environment") and j.get("environment")
                           and reader.compare(i, j)["status"] != "NOT_COMPARABLE"]
    return dict(total=len(runs), vulnerable=counts["VULNERABLE"], blocked=counts["BLOCKED_BY_ACCESS_CONTROL"],
                held=counts["INCONCLUSIVE"], verified=sum(r["state"] == "consistent" for r in runs),
                runs=sorted(runs, key=lambda row: row.get("started", ""), reverse=True),
                recent=[{k: row[k] for k in ("analysis_id", "source", "summary", "created_at")} for row in rows],
                **repo.dashboard(owner))


def build(repo, owner, reports, selection):
    if len(set(selection.runs)) != len(selection.runs):
        raise HTTPException(422, "DUPLICATE_RUN")
    items = reader.selection(reports, selection.runs)
    comp = reader.compare(*items) if len(items) == 2 else None
    obs = dict(status="NO_ASSESSMENT", coverage="평가 미선택", events=0, matches=[], alerts=[])
    analysis, alert, notes = None, None, []
    if selection.analysis:
        analysis = repo.log_analysis(owner, selection.analysis, "alerts", selection.number-1, 1)
        if not analysis:
            raise HTTPException(404, "ANALYSIS_NOT_FOUND")
        if analysis["findings"]:
            key = (selection.analysis, "alerts", selection.number)
            alert = repo.log_finding(owner, *key, 1)
            notes = repo.log_notes(owner, key, 0, 5)
        analysis = {key: analysis[key] for key in ("analysis_id", "source", "summary", "created_at")}
    if items:
        try:
            if bool(selection.start) != bool(selection.end):
                raise ValueError()
            start = (datetime.fromisoformat(selection.start) if selection.start else
                     datetime.fromisoformat(items[0]["started"]) - timedelta(minutes=1))
            end = (datetime.fromisoformat(selection.end) if selection.end else
                   datetime.fromisoformat(items[0]["finished"]) + timedelta(minutes=1))
            if not start.tzinfo or not end.tzinfo or end < start:
                raise ValueError()
            obs = observations.correlate(repo, owner, selection.analysis, items[0], start, end)
        except (ValueError, OverflowError, KeyError):
            raise HTTPException(422, "INVALID_OBSERVATION_RANGE") from None
    for item in items:
        item["control"] = {"VULNERABLE": "CONTROL_FAILED",
                           "BLOCKED_BY_ACCESS_CONTROL": "CONTROL_BLOCKED"}.get(item["verdict"], "INCONCLUSIVE")
    obs["telemetry"] = {"ALERT": "ALERT_OBSERVED", "OBSERVED": "NO_MATCHING_ALERT"}.get(
        obs["status"], "INSUFFICIENT_TELEMETRY")
    return dict(items=items, comparison=comp, observation=obs, analysis=analysis, alert=alert, notes=notes)


def preview(view):
    parts = security_report.sections(view)
    binding = json.dumps([parts, view], sort_keys=True, ensure_ascii=False).encode()
    return dict(sections=parts, digest=sha256(binding).hexdigest())


def attach(router, service, owner, write_owner):
    @router.get("/overview")
    def summary(user: str = Depends(owner)):
        return overview(service.investigations.repo, user, service.library(user))

    @router.post("/review")
    def review(selection: Selection, user: str = Depends(write_owner)):
        view = build(service.investigations.repo, user, service.library(user), selection)
        return dict(**view, preview=preview(view) if view["items"] else None)

    @router.post("/download")
    def download(request: Review, user: str = Depends(write_owner)):
        view = build(service.investigations.repo, user, service.library(user), request.selection)
        checked = preview(view)
        if checked["digest"] != request.digest:
            raise HTTPException(409, "REPORT_CHANGED")
        formats = {"md": "text/markdown", "html": "text/html", "pdf": "application/pdf"}
        return Response(security_report.render(checked["sections"], request.format), media_type=formats[request.format],
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": f'attachment; filename="assessment-{request.digest[:12]}.{request.format}"'})


def context(repo, owner, reports, scope):
    view = build(repo, owner, reports, scope)
    summary = overview(repo, owner, reports)
    view["summary"] = summary
    return view


def projections(view):
    """Eager read-only tools. The model selects fact names, never arguments or destinations."""
    s, items, obs = view["summary"], view["items"], view["observation"]
    a = view["analysis"] or next(iter(s["recent"]), None)
    first = items[0] if items else None
    compare = view["comparison"]
    alert = view["alert"]
    held = [str(n) for n, r in enumerate(s["runs"], 1) if r["verdict"] == "INCONCLUSIVE"]
    reasons = Counter(r.get("reason_code", "SAVED_INPUT_UNREADABLE")
                      for r in s["runs"] if r["verdict"] == "INCONCLUSIVE")
    limits = " ".join(f"{reader.LIMITS.get(key, '대조 근거 부족')} ({count}건)"
                      for key, count in reasons.most_common(5))
    facts = {
        "list_assessments": (f"평가 {s['total']}건 중 취약 {s['vulnerable']}건, 차단 {s['blocked']}건, 보류 {s['held']}건. "
                             + ("최신순 보류 위치 " + ", ".join(held[:10]) if held else "보류 없음")),
        "list_network_alerts": (f"전체 분석 {s['analyses']}건에서 경보 {s['alerts']}건. " +
                                (f"선택 또는 최근 분석의 경보 {a['summary']['alerts']}건, 보류 {a['summary']['deferred']}건" if a else "분석 없음")),
        "get_assessment_summary": f"접근통제 평가 {s['total']}건 · 취약 {s['vulnerable']}건, 차단 {s['blocked']}건, 보류 {s['held']}건. " + limits,
        "get_assessment_evidence": "평가를 선택하세요.",
        "compare_assessments": "평가 두 건을 순서대로 선택하세요.",
        "correlate_saved_observations": obs["coverage"] if not obs["events"] else
            f"평가 A와 식별자가 일치하는 관측 {obs['events']}건, 연관 경보 {len(obs['alerts'])}건",
        "get_alert_evidence": "경보가 있는 분석을 선택하세요.",
        "get_investigation_notes": f"현재 경보의 최근 메모 {len(view['notes'])}건 표시 가능 (최대 5건). 메모 본문은 로컬에서 확인하세요.",
        "generate_report_draft": "평가를 먼저 선택하세요.",
    }
    if first:
        facts["get_assessment_summary"] = " / ".join(f"평가 {k} · {i['verdict']} · {i['detail']} ({i['reason_code']})"
                                                     for k, i in zip("AB", items))
        facts["get_assessment_evidence"] = " / ".join(
            f"평가 {k} · 근거 {i['count']}건 " + " ".join(f"교차 조회 HTTP {e['status']}" for e in i["evidence"] if e["cross"])
            for k, i in zip("AB", items))
        facts["generate_report_draft"] = (f"내부 검토용 초안 · 평가 {len(items)}건 · {first['verdict']} · "
                                          f"{len(security_report.sections(view))}개 절을 Reports에서 확인하세요.")
    if compare:
        facts["compare_assessments"] = compare["status"] + " · " + compare["reason"] + " " + compare["limit"]
    if alert:
        detail = llm.log_facts(alert, False)
        facts["get_alert_evidence"] = " · ".join(detail.values())
    return facts


def route(text):
    for pattern, name in (
        ("보고서|초안", "generate_report_draft"), ("메모", "get_investigation_notes"),
        ("관계|연관|연결|방어", "correlate_saved_observations"), ("비교|차이|전후", "compare_assessments"),
        ("근거|증거", "get_assessment_evidence"), ("최근 분석|네트워크|경보", "list_network_alerts"),
        ("보류|접근통제|선택한 평가", "get_assessment_summary"),
    ):
        if re.search(pattern, text):
            if name == "get_assessment_evidence":
                if "부족" in text or "누락" in text:
                    return "list_assessments"
                if "경보" in text:
                    return "get_alert_evidence"
            return name
    return "list_assessments"


async def respond(model, prompt, view, turns):
    facts = projections(view)
    cloud = prompt.method == "openai"
    question = prompt.question
    if cloud:
        if any(i["state"] != "consistent" for i in view["items"]):
            raise HTTPException(409, "EVIDENCE_MISMATCH")
        sensitive = [i["run"] for i in view["summary"]["runs"]]
        sensitive += [e["id"] for i in view["items"] for e in i["evidence"]]
        if view["alert"]:
            sensitive += [*view["alert"]["event_ids"], view["alert"]["subject"].partition(" ")[2]]
        if view["analysis"]:
            sensitive.append(view["analysis"]["analysis_id"])
        question = llm.sanitize(question, sensitive)
        narrative = await llm.generate(model, question, facts, "workspace", len(facts), turns)
        used = narrative.pop("selected")
    else:
        used = [route(question)]
    answer = dict(question=question, method=prompt.method, model_called=cloud, tools=used,
                  lead=" ".join(facts[name] for name in used),
                  limits="선택한 저장 자료에 한정됩니다. 실제 피해, 행위자의 신원, 로그 수집의 완전성은 확인되지 않습니다.")
    if "generate_report_draft" in used and view["items"]:
        answer["draft"] = security_report.sections(view)
    if "list_assessments" in used:
        answer["pending"] = [dict(position=n, run=r["run"], reason=r["detail"])
                             for n, r in enumerate(view["summary"]["runs"], 1)
                             if r["verdict"] == "INCONCLUSIVE"][:10]
    if cloud:
        answer["narrative"] = narrative
    return {"answer": answer}
