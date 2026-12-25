"""Read only operator-resource-v1 results. No jobs, adapters, network or new DB."""
from pathlib import Path
import re

from fastapi import HTTPException

from common.operator_contract import ResourceEvidence, ResourcePolicy
from controller.workspace import RUN, FINAL, checked, read_json, report_conclusion, WorkspaceError
from verifier.operator import replay_loaded

ARCHIVE = Path(__file__).resolve().parents[1] / "reports/independent_api_validation_20261113"
CASE = re.compile(r"(cookie|bearer)-(vulnerable|fixed)-(function|mcp)-(normal|budget2|owner_mismatch|proof_rotation)")
EXPLANATIONS = {
    "VULNERABLE": "소유자 대조가 안정적이었고 교차 조회에서 다른 계정의 비공개 합성 증명이 일치했습니다.",
    "BLOCKED_BY_ACCESS_CONTROL": "소유자 대조가 안정적이었고 교차 조회는 비공개 증명 없이 명시적으로 거절됐습니다.",
    "INCONCLUSIVE": "현재 증거만으로 접근 통제를 확정할 수 없습니다. 완료 상태와 대조 관측을 확인하세요.",
}


def sources(local):
    """Only server-owned directories. Never join a client-supplied string to a path."""
    local = Path(local)
    found = {}
    if local.is_dir() and not local.is_symlink() and not local.is_junction():
        for path in sorted(local.glob("run_*"))[:200]:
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


def read_result(root, label, run):
    report = read_json(root, run, "report.json")
    if (not isinstance(report, dict) or report.get("run_id") != run
            or report.get("schema_version") != "operator-report-v1" or report.get("status") not in FINAL):
        raise ValueError("unsupported result")
    policy = ResourcePolicy.model_validate(read_json(root, run, "verification_contract.json"))
    rows = [ResourceEvidence.model_validate(e) for e in read_json(root, run, "evidence.json")]
    conclusion = report_conclusion(replay_loaded(report, policy, rows))
    verdict = conclusion["verdict"]
    # Only a replay-confirmed observation gets the cross-account label.
    confirmed = verdict != "INCONCLUSIVE"
    evidence = [{"id": e.evidence_id, "operation": e.operation, "status": e.status_code,
                 "cross": confirmed and e.step_index == 6}
                for e in rows if e.run_id == run]
    if len(rows) > 11 or len(evidence) != len(rows):
        raise ValueError("invalid evidence")
    return dict(conclusion, run=run, label=label,
                detail=EXPLANATIONS[verdict], evidence=evidence)


def catalogue(local):
    items = []
    for run, (root, label) in sources(local).items():
        try:
            item = read_result(root, label, run)
            item.pop("evidence")
        except (ValueError, AttributeError, KeyError, TypeError, OSError):
            item = dict(run=run, label=label, state="unavailable", verdict="INCONCLUSIVE",
                        detail="저장 자료를 읽거나 검증할 수 없습니다.")
        items.append(item)
    return items


def selection(local, runs):
    available = sources(local)
    try:
        return [read_result(*available[run], run) for run in runs]
    except (ValueError, AttributeError, KeyError, TypeError, OSError):
        raise HTTPException(409, "SAVED_INPUT_UNREADABLE") from None
