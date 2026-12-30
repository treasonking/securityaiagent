"""Read only operator-resource-v1 results. No jobs, adapters, network or new DB."""
from pathlib import Path
from dataclasses import dataclass
import re
from datetime import datetime, UTC
from hashlib import sha256
import json

from controller.observations import digest

from fastapi import HTTPException

from common.operator_contract import ResourceEvidence, ResourcePolicy
from controller.workspace import FINAL, checked, read_json, report_conclusion, WorkspaceError
from verifier.operator import replay_loaded

RUN_PATTERN = r"^(?:run_|http-|adapter-)[0-9a-f]{32}$"
RUN = re.compile(RUN_PATTERN)
ARCHIVE = Path(__file__).resolve().parents[1] / "reports/independent_api_validation_20261113"
CASE = re.compile(r"(cookie|bearer)-(vulnerable|fixed)-(function|mcp)-(normal|budget2|owner_mismatch|proof_rotation)")
EXPLANATIONS = {
    "VULNERABLE": "소유자 대조가 안정적이었고 교차 조회에서 다른 계정의 비공개 합성 증명이 일치했습니다.",
    "BLOCKED_BY_ACCESS_CONTROL": "소유자 대조가 안정적이었고 교차 조회는 비공개 증명 없이 명시적으로 거절됐습니다.",
    "INCONCLUSIVE": "현재 증거만으로 접근 통제를 확정할 수 없습니다. 완료 상태와 대조 관측을 확인하세요.",
}


LIMITS = {
    "INCOMPLETE_WORKFLOW": "실행이 끝나지 않아 대조 절차가 불완전합니다.",
    "OWNER_RESOURCE_PROOF_UNPROVEN": "소유자와 리소스의 대응 또는 비공개 증명의 안정성을 확인할 수 없습니다.",
    "REPORT_CONTRACT_MISMATCH": "저장 증거와 보고서의 정책, 사용량 또는 근거 목록이 일치하지 않습니다.",
    "VERDICT_MISMATCH": "최초 판정과 저장 증거의 재판정이 다릅니다.",
    "SAVED_INPUT_UNREADABLE": "저장 자료를 읽을 수 없습니다.",
}


@dataclass(frozen=True)
class Library:
    folder: Path
    repo: object
    owner: str

    def imported(self, *, ids=None):
        if ids == []:
            return {}
        sql = "SELECT resource, projection FROM lab_imports WHERE owner_id=? AND projection IS NOT NULL"
        if ids:
            sql += " AND resource IN (" + ",".join("?" for _ in ids) + ")"
        with self.repo._connect() as db:
            return {r[0]: json.loads(r[1]) for r in db.execute(sql, (self.owner, *(ids or [])))}


def sources(local):
    """Only server-owned directories. Never join a client-supplied string to a path."""
    local = local.folder if isinstance(local, Library) else Path(local)
    found = {}
    if local.is_dir() and not local.is_symlink() and not local.is_junction():
        for path in sorted(local.iterdir()):
            if RUN.fullmatch(path.name) and not path.is_symlink() and not path.is_junction():
                found[path.name] = (local, "저장 평가")
    try:
        entries = read_json(ARCHIVE, "matrix.json")["cases"]
        for entry in entries:
            name, run = entry.get("path"), entry.get("run_id")
            if isinstance(name, str) and CASE.fullmatch(name) and isinstance(run, str) and RUN.fullmatch(run):
                root = checked(ARCHIVE, name, "runs")
                if root.is_dir():
                    found.setdefault(run, (root, "합성 · " + name))
    except (WorkspaceError, AttributeError, KeyError, TypeError, OSError):
        pass  # A deployment may omit the published archive.
    return found


def instant(value):
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        raise ValueError("time zone")
    return dt.astimezone(UTC).isoformat()


def metadata(report, policy, rows, criteria):
    usage = report.get("limits_used", {})
    def count(key):
        value = usage.get(key)
        return value if type(value) is int and value >= 0 else None
    if instant(report["finished_at"]) < instant(report["started_at"]):
        raise ValueError("order")
    return dict(started=instant(report["started_at"]), finished=instant(report["finished_at"]),
                target=report["target_id"], scenario=report["scenario_id"],
                provider=report["provider_mode"], transport=report["tool_transport"],
                policy=policy.profile_id if policy else None, revision=policy.revision if policy else None,
                snapshot=policy.snapshot_sha256 if policy else None, criteria=criteria,
                http=count("http_requests"), tools=count("tool_calls"), count=len(rows),
                original=report["verdict"] if report["verdict"] in EXPLANATIONS else "INCONCLUSIVE")


def legacy(root, label, run, report, files=None):
    from common.schemas import Evidence, RunReport
    from verifier.core import verify_access_control
    from verifier.http import verify_http_access_control

    old = RunReport.model_validate(report)
    if any(not re.fullmatch(r"(?:ev_)?[a-f0-9]{32,64}", v) for v in old.evidence_ids):
        raise ValueError("invalid legacy evidence")
    if old.scenario_id not in ("access-control", "access-control-http") or old.target_id != "lab-web":
        raise ValueError("unsupported")
    rows = [Evidence.model_validate(e) for e in (files["evidence"] if files else read_json(root, run, "evidence.json"))]
    if any(e.run_id != run or not re.fullmatch(r"(?:ev_)?[a-f0-9]{32,64}", e.evidence_id) for e in rows):
        raise ValueError("run")
    http = old.scenario_id == "access-control-http"
    basis = "http_observation" if http else "target_log_correlated"
    valid = (old.verification_basis == basis and old.status == "COMPLETED"
             and old.evidence_ids == [e.evidence_id for e in rows]
             and (http or all(e.server_observation == "target_log_correlated" for e in rows)))
    actual = "INCONCLUSIVE"
    if valid:
        result = verify_http_access_control(rows, run_id=run) if http else verify_access_control(rows)
        if result.verdict in EXPLANATIONS:
            actual = result.verdict
    consistent = valid and actual == old.verdict
    return dict(run=run, label=label, **metadata(report, old.scope_policy, rows, old.schema_version + "/" + basis),
                state="consistent" if consistent else "withheld",
                verdict=actual if consistent else "INCONCLUSIVE", reason_code="LEGACY_REPLAY" if consistent else "LEGACY_UNVERIFIED",
                detail="기존 검증기 재판정 일치" if consistent else "기존 증거 또는 서버 대조가 부족하거나 일치하지 않습니다.",
                evidence=[dict(id=e.evidence_id, request_key=digest(e.request_id), operation=e.method,
                               status=e.status_code, cross=False) for e in rows], environment=None)


def environment(root, run, policy, report):
    # A single published training matrix used ephemeral loopback ports. Never normalize
    # ports or accept changed snapshots for a controller-owned run.
    data = policy.model_dump(mode="json")
    data.pop("proof_commitments")
    if root is not None and root.parent.parent == ARCHIVE:
        case = next((item for item in read_json(ARCHIVE, "matrix.json")["cases"]
                     if item.get("run_id") == run and item.get("path") == root.parent.name), None)
        if (not case or case["worker_snapshot_at_run"] != policy.scope_policy.snapshot_sha256
                or case["planned_snapshot"] != case["worker_snapshot_at_run"]
                or case["transport"] != report["tool_transport"] or case["auth"] != policy.adapter.auth_mode
                or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", policy.origin)):
            return None
        data["origin"] = "published-attachment-loopback"
        data.pop("registry_sha256")
        data["scope_policy"].pop("snapshot_sha256")
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def read_result(root, label, run, files=None):
    report = files["report"] if files else read_json(root, run, "report.json")
    if (not isinstance(report, dict) or report.get("run_id") != run
            or report.get("status") not in FINAL):
        raise ValueError("unsupported result")
    if report.get("schema_version") != "operator-report-v1":
        return legacy(root, label, run, report, files)
    policy = ResourcePolicy.model_validate(files["contract"] if files else read_json(root, run, "verification_contract.json"))
    if (report.get("target_id") != policy.target_id or report.get("scenario_id") != policy.scenario_id
            or report.get("provider_mode") not in ("mock", "openai")
            or report.get("tool_transport") not in ("function", "mcp")
            or report.get("verification_basis") != "operator_http_observation"):
        raise ValueError("report metadata")
    rows = [ResourceEvidence.model_validate(e) for e in (files["evidence"] if files else read_json(root, run, "evidence.json"))]
    conclusion = report_conclusion(replay_loaded(report, policy, rows))
    verdict = conclusion["verdict"]
    # Only a replay-confirmed observation gets the cross-account label.
    confirmed = verdict != "INCONCLUSIVE"
    evidence = [{"id": e.evidence_id, "operation": e.operation, "status": e.status_code,
                 "request_key": digest(e.request_id), "cross": confirmed and e.step_index == 6}
                for e in rows if e.run_id == run]
    if len({e.request_id for e in rows}) != len(rows) or len(rows) > 11 or len(evidence) != len(rows):
        raise ValueError("invalid evidence")
    return dict(conclusion, run=run, label=label,
                detail=LIMITS.get(conclusion["reason_code"], EXPLANATIONS[verdict]), evidence=evidence,
                **metadata(report, policy.scope_policy, rows, policy.contract_version),
                environment=environment(root, run, policy, report))


def catalogue(local):
    items = []
    available = sources(local)
    for run, (root, label) in available.items():
        try:
            item = read_result(root, label, run)
            item.pop("evidence")
        except (ValueError, AttributeError, KeyError, TypeError, OSError):
            item = dict(run=run, label=label, state="unavailable", verdict="INCONCLUSIVE",
                        detail="저장 자료를 읽거나 검증할 수 없습니다.")
        items.append(item)
    if isinstance(local, Library):
        for run, item in local.imported().items():
            if run not in available:
                item.pop("evidence")
                items.append(item)
    return items


def selection(local, runs):
    available = sources(local)
    try:
        imports = local.imported(ids=runs) if isinstance(local, Library) else {}
        return [read_result(*available[run], run) if run in available else imports[run] for run in runs]
    except (ValueError, AttributeError, KeyError, TypeError, OSError):
        raise HTTPException(409, "SAVED_INPUT_UNREADABLE") from None

def compare(a, b):
    reason = None
    fields = ("target", "scenario", "criteria", "provider", "transport", "policy", "revision", "environment")
    if (not a.get("environment") or a["run"] == b["run"] or
            any(a.get(k) != b.get(k) for k in fields) or a["finished"] > b["started"]):
        status = "NOT_COMPARABLE"
        reason = "대상·환경·판정 기준·정책 또는 실행 순서가 맞지 않습니다."
    elif any(r["state"] != "consistent" or r["verdict"] == "INCONCLUSIVE" for r in (a, b)):
        status = "INCONCLUSIVE"
        reason = "증거 또는 대조 조건이 충분하지 않습니다."
    elif a["verdict"] == b["verdict"]:
        status = "PERSISTING"
        reason = "동일 판정이 유지됩니다. 새 개선은 확인되지 않았습니다."
    elif a["verdict"] == "VULNERABLE":
        status = "RESOLVED"
        reason = "후속 관측에서 동일한 교차 조회가 명시적으로 차단됐습니다."
    else:
        status = "REGRESSION"
        reason = "이전 차단과 달리 후속 관측에서 교차 조회가 허용됐습니다."
    return dict(status=status, reason=reason,
                limit="선택한 두 실행 범위만 비교합니다. 코드 수정과의 인과관계와 다른 자원은 별도 확인이 필요합니다.")
