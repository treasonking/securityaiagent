"""Explain one immutable saved finding. Never send stored text to a provider."""
import asyncio
from contextvars import ContextVar
import hashlib
import hmac
import json
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from offline_detection.report_reader import PREVIEW

Mode = Literal["records", "openai"]
Focus = Literal["reason", "evidence", "limits"]


@dataclass(frozen=True)
class DesktopModel:
    """A server-owned model and a lazy key reader for the Windows shortcut only."""
    name: str
    read_key: Callable[[], str] = field(repr=False)
    candidates: tuple[str, ...] = ()
    discovery_required: bool = False


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    question: str = Field(min_length=1, max_length=500)
    page: int = Field(default=1, ge=1, le=1_000_000)
    method: Mode = "records"

    @field_validator("question")
    @classmethod
    def clean(cls, value):
        value = value.strip()
        if not value or not value.replace("\n", " ").isprintable():
            raise ValueError("질문을 확인하세요.")
        return value


class StoredNarrative(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(max_length=6000)
    format: Literal["prose", "table", "sentence"]
    rows: list[list[str]] = Field(max_length=8)
    limitation: str = Field(max_length=2000)
    model: str = Field(max_length=128)
    context_pairs: int = Field(ge=0, le=8)


class Review(Question):
    focus: Focus
    signature: str = Field(pattern=r"^[0-9a-f]{64}$")
    # An optional signed projection. The server never regenerates model prose on save.
    narrative: StoredNarrative | None = None


class Emphasis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    focus: Focus
    references: list[str] = Field(min_length=1, max_length=PREVIEW)


def intent(text: str) -> Focus:
    if re.search("탈취|판단|확정|해킹|위험|한계|침해|악성|유출|안전|compromis|takeover", text, re.I):
        return "limits"
    if re.search("근거|인용|이벤트|증거|증명|evidence", text, re.I):
        return "evidence"
    return "reason"


def validate_page(row):
    if not row:
        raise HTTPException(404, "이 항목의 근거 페이지를 찾을 수 없습니다.")
    ids = row["event_ids"]
    remaining = row["evidence_count"] - (row["page"] - 1) * PREVIEW
    if (not isinstance(ids, list) or not ids or len(ids) != min(remaining, PREVIEW)
            or any(not isinstance(v, str) or not v for v in ids) or len(set(ids)) != len(ids)):
        raise HTTPException(409, "저장된 근거와 항목이 일치하지 않습니다.")


def guidance(row, held):
    if held:
        # v3 already stored the counts in the immutable explanation. Never substitute today's limits.
        counts = re.search(r"필요한 (\d+)개 중 (\d+)개만 관측", row["reason"])
        if not counts or row["rule_id"] != "outbound_spike":
            raise HTTPException(409, "저장된 기준선 표본 수를 확인할 수 없습니다.")
        required, available = map(int, counts.groups())
        if not 0 <= available < required:
            raise HTTPException(409, "저장된 표본 수가 보류 사유와 일치하지 않습니다.")
        return (
            f"과거 송신량 표본이 {required - available}개 구간 부족해 판정을 보류했습니다.",
            f"이 장비의 과거 {required}개 구간이 필요하지만 {available}개만 있습니다. "
            f"표본이 {required - available}개 부족합니다. 현재 구간은 기준선에 포함되지 않아 급증 여부를 판단할 수 없습니다.",
            "같은 장비의 직전 구간별 송신량과 수집 누락 여부를 확인하세요.",
        )
    if row["rule_id"] == "login_after_failures":
        return (
            "같은 계정의 반복 인증 실패 뒤 로그인 성공이 기록됐습니다.",
            "이 기록만으로 계정 탈취를 확정할 수 없습니다. 본인 재시도와 타인의 로그인을 구별할 수 없습니다.",
            "실패와 성공의 순서를 확인하세요. 별도로 본인 확인, 접속 기기와 다중 인증 기록을 대조하세요.",
        )
    if row["rule_id"] == "denied_ports":
        return (
            "같은 출발지에서 여러 포트로 향한 연결이 거절됐습니다.",
            "연결 거절만으로 공격 의도나 침입 성공 여부를 판단할 수 없습니다.",
            "거절된 포트와 시간 간격을 확인하고 허용된 점검 일정과 대조하세요.",
        )
    if row["rule_id"] == "outbound_spike":
        return (
            "이 장비의 송신량이 과거 구간에 비해 급증했습니다.",
            "송신량만으로 전송 내용이나 정보 유출 여부를 판단할 수 없습니다.",
            "직전 구간과 현재 구간의 송신량을 비교하고 정기 백업 일정과 대조하세요.",
        )
    raise HTTPException(409, "지원하는 저장 규칙을 확인할 수 없습니다.")


async def model_focus(model_id: str | DesktopModel, payload):
    """Old /ask clients consented only to opaque focus selection."""
    return await run_structured(model_id, payload, Emphasis,
        "Choose a focus for the selected question: reason, evidence or limits. "
        "Return all and only the given opaque references in their original order.")


# Set only by the opt-in synthetic comparison command. No prompts or keys.
generation_budget = ContextVar("synthetic_evaluation_budget", default=None)
usage_meter = ContextVar("investigation_usage", default=None)


async def run_structured(model_id, payload, schema, instructions, *, output_limit=None):
    from agents import Agent, ModelSettings, OpenAIResponsesModel, RunConfig, Runner
    from openai import APIConnectionError, APIStatusError, AsyncOpenAI

    # Keep this client local to the opt-in request. Never inherit another agent's endpoint,
    # custom headers, redirects or retries. One Runner turn alone does not cap HTTP attempts.
    if os.getenv("OPENAI_CUSTOM_HEADERS"):
        raise HTTPException(503, "OPENAI_CONFIGURATION")
    if isinstance(model_id, DesktopModel):
        try:
            key = model_id.read_key()
        except (OSError, ValueError):
            raise HTTPException(503, "OPENAI_CONFIGURATION") from None
        model_id = model_id.name
    else:
        key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise HTTPException(503, "OPENAI_CONFIGURATION")
    meter = usage_meter.get()

    async def count_request(request):
        budget=generation_budget.get()
        if budget is not None:
            budget.reserve(request)
        if meter is not None:
            meter["requests"] += 1

    async def count_response(response):
        if response.is_success:
            meter["http_ok"] = meter.get("http_ok", 0) + 1

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as http:
        if meter is not None:
            http.event_hooks["response"].append(count_response)
        if meter is not None or generation_budget.get() is not None:
            http.event_hooks["request"].append(count_request)
        client = AsyncOpenAI(api_key=key, base_url="https://api.openai.com/v1",
                             max_retries=0, http_client=http)
        agent = Agent(
            name="Saved finding review",
            instructions=instructions,
            model=OpenAIResponsesModel(model_id, client),
            model_settings=ModelSettings(store=False, max_tokens=output_limit),
            output_type=schema,
        )
        try:
            result = await Runner.run(agent, json.dumps(payload, ensure_ascii=False), max_turns=1,
                                      run_config=RunConfig(tracing_disabled=True))
        except APIStatusError as exc:
            code = {401: "OPENAI_AUTH", 403: "OPENAI_PERMISSION", 404: "OPENAI_MODEL",
                    429: "OPENAI_LIMIT"}.get(exc.status_code, "OPENAI_SERVICE")
            raise HTTPException(503, code) from None
        except APIConnectionError:
            raise HTTPException(503, "OPENAI_SERVICE") from None
    if meter is not None:
        meter["generated"] = int(result.final_output is not None)
        usage = result.context_wrapper.usage
        meter.update(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)
    return schema.model_validate(result.final_output)


async def choose_focus(model_id, row, held, request):
    category = intent(request.question)
    if request.method == "records":
        return category
    if not model_id:
        raise HTTPException(403, "이 환경에서는 외부 모델을 사용할 수 없습니다.")
    # A fresh namespace per request prevents references from another finding being accepted.
    refs = [secrets.token_hex(12) for _ in row["event_ids"]]
    payload = {"question_type": category, "deferred": held, "count": row["evidence_count"],
               "references": list(refs)}
    try:
        result = await asyncio.wait_for(model_focus(model_id, payload), timeout=20)
        if result.references != refs:
            raise ValueError("unverified references")
        return result.focus
    except HTTPException:
        raise
    except TimeoutError:
        raise HTTPException(504, "OPENAI_TIMEOUT") from None
    except Exception:
        raise HTTPException(502, "모델 응답이나 인용을 확인할 수 없어 답변을 만들지 않았습니다.") from None


def references(key, row):
    return [dict(analysis_id=key[0], section=key[1], number=key[2], page=row["page"],
                 position=i, event_id=value) for i, value in enumerate(row["event_ids"], 1)]


def describe(key, row, request, focus):
    validate_page(row)
    analysis_id, section, number = key
    scope = {"analysis_id": analysis_id, "section": section, "number": number}
    if number != row["number"] or request.page != row["page"]:
        raise HTTPException(409, "저장된 항목의 위치가 바뀌었습니다.")
    summary, limits, check = guidance(row, section == "deferred")
    ids = row["event_ids"]
    evidence = f"근거 {row['evidence_count']}개 중 {row['page']}쪽의 {len(ids)}개를 인용했습니다."
    lead = {"reason": summary, "limits": limits, "evidence": evidence}[focus]
    return {
        **scope, "page": row["page"], "question": request.question, "focus": focus,
        "method": request.method, "model_called": request.method == "openai",
        "lead": lead, "limits": limits, "check": check, "citations": references(key, row),
        "facts": {k: row[k] for k in ("rule_id", "title", "subject", "start", "end", "values",
                                      "limits", "reason", "evidence_count")},
    }


def canonical(owner, answer):
    return json.dumps([owner, answer], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode()


class Investigations:
    def __init__(self, repo, model_id):
        self.repo = repo
        self.model_id = model_id
        # Only a reviewed preview may be saved. Reopening stored notes needs no session key.
        self.key = secrets.token_bytes(32)

    def sign(self, owner, answer):
        return hmac.digest(self.key, canonical(owner, answer), "sha256").hex()

    async def ask(self, owner, key, request):
        row = await asyncio.to_thread(self.repo.log_finding, owner, *key, request.page)
        validate_page(row)
        guidance(row, key[1] == "deferred")
        focus = await choose_focus(self.model_id, row, key[1] == "deferred", request)
        answer = describe(key, row, request, focus)
        return {"answer": answer, "review": {**request.model_dump(), "focus": focus,
                                             "signature": self.sign(owner, answer)}}

    def save(self, owner, key, review):
        def checked(row):
            answer = describe(key, row, review, review.focus)
            if review.narrative is not None:
                answer["narrative"] = review.narrative.model_dump()
            if not hmac.compare_digest(self.sign(owner, answer), review.signature):
                raise HTTPException(409, "확인한 답변 또는 근거가 달라졌습니다. 다시 질문하세요.")
            return hashlib.sha256(canonical(owner, answer)).hexdigest(), answer

        note_id = self.repo.save_log_note(owner, key, review.page, checked)
        return {"note_id": note_id}

    def notes(self, owner, key, page):
        size = 5
        items = self.repo.log_notes(owner, key, (page - 1) * size, size + 1)
        return {"items": items[:size], "has_more": len(items) > size}

    def reopen(self, owner, key, note_id):
        answer = self.repo.log_note(owner, key, note_id)
        if answer is None:
            raise HTTPException(404, "선택한 항목의 메모가 아닙니다.")
        # Preserve the reviewed wording. Recheck the underlying facts and IDs on each read.
        if note_id != hashlib.sha256(canonical(owner, answer)).hexdigest():
            raise HTTPException(409, "저장된 메모를 확인할 수 없습니다.")
        item = self.repo.log_finding(owner, *key, answer["page"])
        if (not item or (answer["analysis_id"], answer["section"], answer["number"]) != key
                or any(item.get(k) != v for k, v in answer["facts"].items())
                or answer["citations"] != references(key, item)):
            raise HTTPException(409, "저장된 메모와 현재 근거가 일치하지 않습니다.")
        return {"answer": answer}
