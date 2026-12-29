"""Local JSONL analysis and authenticated, paged access to immutable results."""

import asyncio
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from controller.observations import index
from controller.log_investigation import Investigations, Question, Review
from controller.repository import Repository
from offline_detection.detail import RULES, _explain
from offline_detection.engine import open_report
from offline_detection.report_reader import PREVIEW, Preview

ROOT = Path(__file__).resolve().parents[1] / "offline_detection"
SAMPLES = {name: ROOT / "samples" / f"{name}.jsonl" for name in ("exercise", "normal")}
MAX_BYTES = 5 * 1024 * 1024
PAGE_SIZE = 20
Section = Literal["alerts", "deferred"]
AnalysisId = Annotated[str, PathParam(pattern=r"^log_[0-9a-f]{32}$")]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
Number = Annotated[int, PathParam(ge=1, le=1_000_000)]


def findings(report):
    for section in ("alerts", "deferred"):
        for number, row in enumerate(report.rows(section, stream_ids=True), 1):
            rule = row["rule_id"]
            title, kind, key = RULES[rule]
            observed = row["observed"]
            # Adapt only the small arrays the existing CLI formatter describes.
            for field in ("ports", "baseline_bytes"):
                if field in observed:
                    values = observed[field]
                    observed[field] = Preview(values[:PREVIEW], len(values))
            values, limits, reason = _explain(rule, observed, row["criteria"], section == "deferred")
            details = {
                "rule_id": rule, "title": title, "subject": f"{kind} {observed[key]}",
                "start": row["start"], "end": row["end"],
                "values": values, "limits": limits, "reason": reason,
            }
            if "current_first_at" in observed:
                details.update(current_start=observed["current_first_at"],
                               current_end=observed["current_last_at"])
            yield section, number, details, row["event_ids"]


def analyze(repo: Repository, owner: str, path: Path, source: str, *, transaction=None):
    with open_report(path, ROOT / "rules.json") as report:
        result = {
            "source": source, "summary": report.summary,
            "status": "completed" if report.summary["accepted"] else "invalid",
            "errors": list(islice(report.rows("errors"), 10)),
        }
        data = owner, dict(result, indexed=True), findings(report), PREVIEW, index(path)
        if transaction is not None:
            return repo.insert_log(transaction, *data)
        return repo.save_log_analysis(*data)


async def receive(request: Request, path: Path):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-ndjson":
        raise HTTPException(415, "JSONL 파일 한 개를 선택하세요.")
    size = request.headers.get("content-length")
    if size is not None and (not size.isascii() or not size.isdecimal() or len(size) > 20):
        raise HTTPException(400, "올바르지 않은 전송 길이입니다.")
    too_large = HTTPException(413, "파일 크기가 업로드 한도를 초과했습니다.")
    if size is not None and int(size) > MAX_BYTES:
        raise too_large
    total = 0
    with path.open("xb") as out:
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_BYTES:
                raise too_large
            out.write(chunk)
    if size is not None and total != int(size):
        raise HTTPException(400, "업로드가 완료되지 않았습니다.")


def attach_log_analysis(app, repo: Repository, owner, write_owner, model_id=None, *, investigations=None):
    router = APIRouter(prefix="/api/offline-logs")
    investigations = investigations or Investigations(repo, model_id)
    gate = asyncio.Lock()

    async def submit(user, *, request=None, sample=None):
        if gate.locked():
            raise HTTPException(409, "다른 분석이 진행 중입니다. 잠시 후 다시 시도하세요.")
        async with gate:
            try:
                if sample is not None:
                    return await run_in_threadpool(analyze, repo, user, ROOT / "samples/linked.jsonl" if sample == "linked" else SAMPLES[sample], sample)
                with TemporaryDirectory(prefix="securityai-log-") as folder:
                    path = Path(folder) / "input.jsonl"
                    await receive(request, path)
                    return await run_in_threadpool(analyze, repo, user, path, "upload")
            except HTTPException:
                raise
            except ClientDisconnect:
                raise HTTPException(400, "업로드가 중단됐습니다.") from None
            except Exception:
                # Never log or return input fields or parser/SQLite exception text.
                raise HTTPException(500, "분석을 완료하지 못했습니다. 이력을 확인하세요.") from None

    @router.post("", status_code=201)
    async def upload(request: Request, user: str = Depends(write_owner)):
        return await submit(user, request=request)

    @router.post("/samples/{name}", status_code=201)
    async def sample(name: Literal["exercise", "normal", "linked"], user: str = Depends(write_owner)):
        return await submit(user, sample=name)

    @router.get("")
    def history(page: Page = 1, user: str = Depends(owner)):
        rows = repo.log_history(user, (page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
        return {"items": rows[:PAGE_SIZE], "has_more": len(rows) > PAGE_SIZE}

    @router.get("/{analysis_id}")
    def result(analysis_id: AnalysisId, section: Section = "alerts", page: Page = 1,
               user: str = Depends(owner)):
        data = repo.log_analysis(user, analysis_id, section, (page - 1) * PAGE_SIZE, PAGE_SIZE)
        if not data:
            raise HTTPException(404, "분석 이력을 찾을 수 없습니다.")
        return {**data, "section": section, "page": page, "page_size": PAGE_SIZE}

    @router.get("/{analysis_id}/{section}/{number}")
    def detail(analysis_id: AnalysisId, section: Section, number: Number,
               page: Page = 1, user: str = Depends(owner)):
        data = repo.log_finding(user, analysis_id, section, number, page)
        if not data:
            raise HTTPException(404, "선택한 근거를 찾을 수 없습니다.")
        return {**data, "analysis_id": analysis_id, "section": section, "page_size": PREVIEW}

    @router.post("/{analysis_id}/{section}/{number}/ask")
    async def ask(analysis_id: AnalysisId, section: Section, number: Number,
                  question: Question, user: str = Depends(write_owner)):
        if question.method == "openai" and getattr(model_id, "discovery_required", False):
            # Desktop accounts must use the session-bound /assistant/dialogue route.
            raise HTTPException(403, "USE_ASSISTANT_SESSION")
        return await investigations.ask(user, (analysis_id, section, number), question)

    @router.post("/{analysis_id}/{section}/{number}/notes")
    def save(analysis_id: AnalysisId, section: Section, number: Number,
             review: Review, user: str = Depends(write_owner)):
        return investigations.save(user, (analysis_id, section, number), review)

    @router.get("/{analysis_id}/{section}/{number}/notes")
    def notes(analysis_id: AnalysisId, section: Section, number: Number,
              page: Page = 1, user: str = Depends(owner)):
        return investigations.notes(user, (analysis_id, section, number), page)

    @router.get("/{analysis_id}/{section}/{number}/notes/{note_id}")
    def reopen(analysis_id: AnalysisId, section: Section, number: Number,
               note_id: Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")],
               user: str = Depends(owner)):
        return investigations.reopen(user, (analysis_id, section, number), note_id)

    app.include_router(router)
