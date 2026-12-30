"""Authenticated, single-process conversations. No filesystem parameters, model tools or writes to reports."""
import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
import json
import secrets
from pathlib import Path
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from controller import integrated, orchestrator, model_catalog
from controller.log_investigation import DesktopModel
from controller import assessment_reader as evaluations
from controller import grounded_answer as llm
from controller.log_investigation import (
    Investigations, Mode, Question, describe, guidance, intent, validate_page,
)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LogScope(Strict):
    analysis_id: str = Field(pattern=r"^log_[0-9a-f]{32}$")
    section: Literal["alerts", "deferred"]
    number: int = Field(ge=1, le=1_000_000)
    page: int = Field(ge=1, le=1_000_000)


class ReportScope(Strict):
    runs: list[Annotated[str, Field(pattern=evaluations.RUN_PATTERN)]] = Field(min_length=1, max_length=2)


class Choice(Strict):
    method: Mode
    model: str | None = Field(default=None, max_length=60)


class Command(Strict):
    scope: LogScope | ReportScope | integrated.Selection
    action: Literal["read", "reset", "ask"]
    prompt: Question | None = None
    revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def stamp(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Thread:
    fingerprint: str
    turns: list = field(default_factory=list)
    busy: bool = False
    revision: str = field(default_factory=lambda: secrets.token_hex(32))


@dataclass
class Login:
    expires: float
    method: Mode = "records"
    chosen: str | None = None
    available: list[str] | None = None
    workspace: orchestrator.Workspace = field(default_factory=orchestrator.Workspace)
    threads: OrderedDict = field(default_factory=OrderedDict)


class Dialogues:
    def __init__(self, repo, model, reports, ttl, network=None):
        self.investigations = Investigations(repo, model)
        self.network = network
        self.reports = Path(reports)
        self.ttl = ttl
        self.sessions = OrderedDict()

    def discard(self, token):
        state = self.sessions.pop(stamp(token), None)
        if state:
            state.workspace.close()

    def session(self, token):
        now = time.monotonic()
        for key, state in list(self.sessions.items()):
            if state.expires <= now:
                state.workspace.close()
                del self.sessions[key]
        key = stamp(token)
        if key not in self.sessions:
            if len(self.sessions) >= 32:
                self.sessions.popitem(last=False)[1].workspace.close()
            self.sessions[key] = Login(now + self.ttl)
        self.sessions.move_to_end(key)
        return self.sessions[key]

    def enabled(self, state):
        model = self.investigations.model_id
        if state.available is not None:
            return state.available
        if not model or getattr(model, "discovery_required", False):
            return []
        return [getattr(model, "name", model)]

    def selected(self, state):
        model = self.investigations.model_id
        enabled = self.enabled(state)
        if not enabled:
            return None
        name = state.chosen or enabled[0]
        if name not in enabled:
            raise HTTPException(403, "OPENAI_CONFIGURATION")
        return DesktopModel(name, model.read_key) if isinstance(model, DesktopModel) else name

    def mode(self, state):
        model = self.selected(state)
        return dict(method=state.method, model=getattr(model, "name", model),
                    configured=model_catalog.configured(self.investigations.model_id),
                    available=self.enabled(state), can_check=bool(self.investigations.model_id),
                    checked=state.available is not None)

    def library(self, owner):
        return evaluations.Library(self.reports, self.investigations.repo, owner)

    def read(self, owner, scope):
        if isinstance(scope, integrated.Selection):
            return integrated.context(self.investigations.repo, owner, self.library(owner), scope)
        if isinstance(scope, ReportScope):
            if len(set(scope.runs)) != len(scope.runs):
                raise HTTPException(422, "DUPLICATE_RUN")
            return evaluations.selection(self.library(owner), scope.runs)
        row = self.investigations.repo.log_finding(
            owner, scope.analysis_id, scope.section, scope.number, scope.page)
        validate_page(row)
        guidance(row, scope.section == "deferred")
        return row

    async def respond(self, owner, scope, source, prompt, turns, model):
        if isinstance(scope, integrated.Selection):
            return await integrated.respond(model, prompt, source, turns)
        cloud = prompt.method == "openai"
        if isinstance(scope, LogScope):
            key = (scope.analysis_id, scope.section, scope.number)
            held = scope.section == "deferred"
            if prompt.page != scope.page:
                raise HTTPException(409, "PAGE_CHANGED")
            if cloud:
                question = llm.sanitize(prompt.question, [
                    *source["event_ids"], source["subject"].partition(" ")[2], scope.analysis_id])
                narrative = await llm.generate(model, question, llm.log_facts(source, held),
                                               {"rule": source["rule_id"], "deferred": held},
                                               len(source["event_ids"]), turns)
                prompt = prompt.model_copy(update={"question": question})
            # The record card remains deterministic. Only local mode uses intent classification.
            focus = "reason" if cloud else intent(prompt.question)
            answer = describe(key, source, prompt, focus)
            review = {**prompt.model_dump(), "focus": focus}
            if cloud:
                review["narrative"] = answer["narrative"] = narrative
            review["signature"] = self.investigations.sign(owner, answer)
            return {"answer": answer, "review": review}

        ids = [e["id"] for item in source for e in item["evidence"]]
        question = prompt.question
        if cloud:
            if any(item["state"] != "consistent" for item in source):
                raise HTTPException(409, "EVIDENCE_MISMATCH")
            question = llm.sanitize(question, [*ids, *scope.runs])
        facts = llm.evaluation_facts(source)
        answer = dict(question=question, method=prompt.method, model_called=cloud,
                      lead="\n".join(facts.values()),
                      limits="등록한 두 계정과 해당 관측 범위에 한정됩니다. 실제 피해나 수정의 원인은 확인할 수 없습니다.")
        if cloud:
            answer["narrative"] = await llm.generate(model, question, facts, "operator-resource-v1",
                                                       len(ids), turns)
        return {"answer": answer}

    async def execute(self, owner, token, cmd):
        state = self.session(token)
        key = stamp(cmd.scope.model_dump())
        prior = state.threads.get(key)
        source = await asyncio.to_thread(self.read, owner, cmd.scope)
        fingerprint = stamp(source)
        thread = state.threads.get(key)
        if thread is not prior and (not thread or thread.fingerprint != fingerprint):
            raise HTTPException(409, "DIALOGUE_CHANGED")
        if not thread or thread.fingerprint != fingerprint or cmd.action == "reset":
            thread = state.threads[key] = Thread(fingerprint)
        state.threads.move_to_end(key)
        if len(state.threads) > 12:
            state.threads.popitem(last=False)
        if cmd.action == "ask":
            if (not cmd.prompt or cmd.prompt.method != state.method or cmd.revision != thread.revision
                    or thread.busy or self.sessions.get(stamp(token)) is not state):
                raise HTTPException(409, "DIALOGUE_CHANGED")
            thread.busy = True
            try:
                result = await self.respond(owner, cmd.scope, source, cmd.prompt, thread.turns, self.selected(state))
                refreshed = await asyncio.to_thread(self.read, owner, cmd.scope)
                if (stamp(refreshed) != fingerprint or state.threads.get(key) is not thread
                        or self.sessions.get(stamp(token)) is not state):
                    raise HTTPException(409, "DIALOGUE_CHANGED")
                answer = result["answer"]
                context = {}
                if "narrative" in answer:
                    n = answer["narrative"]
                    context = {"question": answer["question"], "answer": n["text"] or n["rows"],
                               "limitation": n["limitation"]}
                thread.turns.append(dict(method=cmd.prompt.method, context=context, result=result))
                thread.turns[:] = thread.turns[-llm.MAX_PAIRS:]
                thread.revision = secrets.token_hex(32)
            finally:
                thread.busy = False
        return dict(**self.mode(state), revision=thread.revision,
                    turns=[t["result"] for t in thread.turns],
                    evaluations=source if isinstance(cmd.scope, ReportScope) else [])


def attach_dialogues(app, repo, owner, write_owner, model, reports, ttl, *, network=None):
    service = Dialogues(repo, model, reports, ttl, network)
    router = APIRouter(prefix="/api/offline-logs/assistant")

    @router.get("/mode")
    async def mode(request: Request, user: str = Depends(owner)):
        return service.mode(service.session(request.cookies["sl_session"]))

    @router.post("/mode")
    async def choose(request: Request, choice: Choice, user: str = Depends(write_owner)):
        state = service.session(request.cookies["sl_session"])
        chosen = choice.model or service.mode(state)["model"]
        if (choice.method == "openai" or choice.model) and chosen not in service.enabled(state):
            raise HTTPException(403, "OPENAI_CONFIGURATION")
        if state.method != choice.method or chosen != state.chosen:
            state.workspace.close()
        if chosen != state.chosen:
            state.workspace.jobs.clear()
            state.threads.clear()
        state.chosen, state.method = chosen, choice.method
        return service.mode(state)

    @router.post("/models/check")
    async def check_models(request: Request, user: str = Depends(write_owner)):
        state = service.session(request.cookies["sl_session"])
        names = await model_catalog.available(model, model_catalog.configured(model))
        state.available = names
        if state.chosen not in names:
            state.workspace.close()
            state.workspace.jobs.clear()
            state.threads.clear()
            state.method = "records"
            state.chosen = None
        return service.mode(state)

    @router.get("/evaluations")
    def catalogue(user: str = Depends(owner)):
        return evaluations.catalogue(service.library(user))

    @router.post("/dialogue")
    async def dialogue(request: Request, cmd: Command, user: str = Depends(write_owner)):
        return await service.execute(user, request.cookies["sl_session"], cmd)

    from controller import lab_import
    lab_import.attach(router, service, owner, write_owner)
    integrated.attach(router, service, owner, write_owner)
    orchestrator.attach(router, service, owner, write_owner)
    app.include_router(router)
    return service
