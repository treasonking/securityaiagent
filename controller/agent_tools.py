"""Read-only accessors with no model-supplied arguments or identifier-bearing outputs."""
from collections import Counter
from dataclasses import dataclass
import re
from typing import Literal, get_args

from fastapi import HTTPException

from controller import assessment_reader as reader, grounded_answer, integrated, security_controls
from controller.code_review import PRIORITY
from controller.log_investigation import validate_page
from controller.network import tools as monitoring

Tool = Literal["list_assessments", "get_assessment_detail", "get_assessment_evidence",
               "compare_assessments", "list_network_alerts", "get_alert_detail",
               "get_investigation_notes", "correlate_saved_observations",
               "get_security_review_summary", "get_regression_results", "generate_report_draft",
               "get_local_network_summary", "list_managed_assets", "get_asset_observations", "get_traffic_summary",
               "list_monitoring_alerts", "get_monitor_health", "compare_observation_periods"]
NAMES = get_args(Tool)


@dataclass(frozen=True)
class Result:
    count: int
    summary: str
    sufficient: bool = True
    # Local UI links to the cited records. Never part of a model request.
    refs: tuple = ()


class Sources:
    def __init__(self, service, owner, selection, review):
        self.repo, self.owner = service.investigations.repo, owner
        self.folder, self.scope, self.review = service.library(owner), selection, review
        self.items = None
        self.network = monitoring.Reader(service.network, selection.monitoring) if service.network else None

    @property
    def available(self):
        return [name for name in NAMES if self.network or name not in monitoring.NAMES]

    def read(self, name):
        if name not in NAMES:
            raise HTTPException(422, "UNKNOWN_TOOL")
        if name in monitoring.NAMES:
            if not self.network:
                return Result(0, "이 실행 환경에서는 네트워크 모니터링을 사용하지 않습니다.", False)
            count, summary, sufficient, refs = self.network.read(name)
            return Result(count, summary, sufficient, tuple(refs))
        return getattr(self, name)()

    def selected(self):
        if self.items is None:
            self.items = reader.selection(self.folder, self.scope.runs)
        return self.items

    def list_assessments(self):
        rows = reader.catalogue(self.folder)
        counts = Counter(row["verdict"] for row in rows)
        return Result(len(rows), f"평가 {len(rows)}건 · 취약 {counts['VULNERABLE']}건 · "
                      f"차단 {counts['BLOCKED_BY_ACCESS_CONTROL']}건 · 보류 {counts['INCONCLUSIVE']}건", bool(rows))

    def get_assessment_detail(self):
        items = self.selected()
        return Result(len(items), " / ".join(f"평가 {k} · {i['verdict']} · {i['detail']}"
                      for k, i in zip("AB", items)) or "평가를 선택하세요.",
                      bool(items) and all(i["state"] == "consistent" and i["verdict"] != "INCONCLUSIVE" for i in items))

    def get_assessment_evidence(self):
        items = self.selected()
        count = sum(len(i["evidence"]) for i in items)
        return Result(count, " / ".join(f"평가 {k} · {i['verdict']} · {i['detail']} · 근거 {len(i['evidence'])}건 " + " ".join(
            f"교차 HTTP {e['status']}" for e in i["evidence"] if e["cross"]) for k, i in zip("AB", items))
            or "평가를 선택하세요.", bool(count) and all(i["state"] == "consistent" for i in items))

    def compare_assessments(self):
        items = self.selected()
        if len(items) != 2:
            return Result(len(items), "비교할 평가 두 건이 필요합니다.", False)
        comp = reader.compare(*items)
        comparable = comp["status"] not in ("NOT_COMPARABLE", "INCONCLUSIVE")
        summary = " · ".join(comp[k] for k in ("status", "reason", "limit"))
        if comparable:
            summary += " · " + self.get_assessment_detail().summary
        return Result(2, summary, comparable)

    def list_network_alerts(self):
        if self.scope.analysis:
            row = self.repo.log_analysis(self.owner, self.scope.analysis, "alerts", 0, 1)
            if not row:
                raise HTTPException(404, "ANALYSIS_NOT_FOUND")
            s = row["summary"]
            return Result(s["alerts"], f"선택 분석 경보 {s['alerts']}건 · 보류 {s['deferred']}건")
        s = self.repo.dashboard(self.owner)
        return Result(s["analyses"], f"분석 {s['analyses']}건 · 경보 {s['alerts']}건", bool(s["analyses"]))

    def get_alert_detail(self):
        s = self.scope
        row = s.analysis and self.repo.log_finding(self.owner, s.analysis, "alerts", s.number, 1)
        if not row:
            return Result(0, "경보가 있는 분석을 선택하세요.", False)
        validate_page(row)
        return Result(row["evidence_count"], " · ".join(grounded_answer.log_facts(row, False).values()))

    def get_investigation_notes(self):
        s = self.scope
        rows = self.repo.log_notes(self.owner, (s.analysis, "alerts", s.number), 0, 5) if s.analysis else []
        return Result(len(rows), f"선택 경보 최근 메모 {len(rows)}건 · 최대 5건, 본문은 로컬 전용", bool(rows))

    def correlate_saved_observations(self):
        if not self.scope.analysis or not self.scope.runs:
            return Result(0, "평가와 분석을 함께 선택하세요.", False)
        obs = integrated.build(self.repo, self.owner, self.folder, self.scope)["observation"]
        return Result(obs["events"], f"{obs['coverage']} · 일치 {obs['events']}건 · 연관 경보 {len(obs['alerts'])}건",
                      obs["status"] in ("OBSERVED", "ALERT"))

    def get_security_review_summary(self):
        if not self.review:
            return Result(0, "Code Review에서 파일을 먼저 확인하세요.", False)
        rows = self.review["findings"]
        labels = Counter(r["label"] for r in rows)
        priorities = list(dict.fromkeys(r["action"] for r in rows if r["key"] in PRIORITY))
        return Result(len(rows), f"파일 {self.review['files']}개 · " +
                      " / ".join(f"{k} {v}건" for k, v in labels.items()) +
                      " · 우선 확인 " + (" → ".join(priorities) or "직접 확인 필요") +
                      " · 미확인 " + (", ".join(self.review["unknown"]) or "없음") +
                      " · 정적 표기만 확인, 동작 미검증", bool(rows))

    def get_regression_results(self):
        rows = security_controls.snapshot()
        return Result(len(rows), "SecurityAI 등록 테스트 · " + " / ".join(
            f"{r['label']} {r['before']}→{r['after']} {r['change']}" for r in rows),
            all(r["change"] != "INCONCLUSIVE" for r in rows))

    def generate_report_draft(self):
        if not self.scope.runs:
            return Result(0, "평가 미선택 · 개발자 메모에는 조회된 근거만 포함됩니다.", False)
        view = integrated.build(self.repo, self.owner, self.folder, self.scope)
        sections = integrated.preview(view)["sections"]
        return Result(len(sections), f"내부 평가 보고서 {len(sections)}개 절 생성 · Reports에서 검토 후 내보내기",
                      all(i["state"] == "consistent" for i in view["items"]))


def local_plan(text, scope, has_review, previous, network=False):
    """Offline only. Select complementary reads, then expand from actual data."""
    picks = monitoring.plan(text, bool(scope.monitoring)) if network else []
    if picks:
        return picks
    if re.search("방금|이어서|위 결과|다시", text):
        picks.extend(previous)
    if re.search("코드|프로젝트|개인정보|로그에|우선|구현|보안 정책|개발자", text):
        picks.append("get_security_review_summary")
    if re.search("회귀|테스트|실패한|보안 정책|약화|우선|프로젝트|개발자", text):
        picks.append("get_regression_results")
    if re.search("비교|차이|전후", text) and not picks:
        picks.append("compare_assessments")
    if re.search("연관|상관|연결|방어", text):
        picks.append("correlate_saved_observations")
    if "메모" in text:
        picks.append("get_investigation_notes")
    if re.search("경보|네트워크", text):
        picks.append("list_network_alerts")
    if re.search("근거|증거|보류|부족|평가", text):
        picks.append("get_assessment_detail" if scope.runs else "list_assessments")
        if has_review and "부족" in text:
            picks.append("get_security_review_summary")
    if re.search("보고서|초안", text) and (scope.runs or not picks):
        picks.append("generate_report_draft")
    return list(dict.fromkeys(picks or previous or
                (["get_assessment_detail"] if scope.runs else ["list_assessments", "list_network_alerts"])))


def expand(results, scope):
    more = []
    if scope.runs and any(k in results and results[k].count for k in
                          ("get_assessment_detail", "compare_assessments", "generate_report_draft")):
        more.append("get_assessment_evidence")
    if scope.analysis and any(k in results and results[k].count for k in
                              ("list_network_alerts", "correlate_saved_observations")):
        more.append("get_alert_detail")
    return [k for k in more if k not in results]
