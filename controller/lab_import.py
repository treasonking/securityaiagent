"""Import only redacted local exports. No server paths, archive extraction or target I/O."""
import hashlib
import json
import re
import secrets
import sqlite3
import tempfile
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from common.operator_contract import ResourceEvidence
from common.schemas import utc_now
from controller import assessment_reader as reader
from controller.offline_logs import analyze
from controller.observations import digest
from offline_detection.records import DECODER, parse_event, parse_object

MAX_BYTES = 12 * 1024 * 1024
FILES = {"report", "contract", "evidence", "replay", "reproduction"}
SECRET = re.compile(r"(?i)(?:\bsk-[\w-]{12,}|-----BEGIN |Bearer\s+\S|(?:password|cookie|token|authorization)\s*[:=])")
SENSITIVE = {"password", "secret", "api_key", "authorization", "cookie", "token", "session",
             "access_token", "refresh_token", "raw_proof", "response_body", "body", "private_key"}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def check_values(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "credential_placeholders" and v == {
                    "user-a": "<ACCOUNT_A_LOGIN> / <ACCOUNT_A_PASSWORD>",
                    "user-b": "<ACCOUNT_B_LOGIN> / <ACCOUNT_B_PASSWORD>",
                    "session": "<COOKIE_OR_BEARER_FROM_LOGIN>"}:
                continue
            if k.lower() in SENSITIVE or k == "credential_placeholders":
                raise ValueError()
            check_values(v)
    elif isinstance(value, list):
        for v in value:
            check_values(v)
    elif isinstance(value, str) and SECRET.search(value):
        raise ValueError()


def reconcile(replay, run, verdict, count, reason):
    if not isinstance(replay, dict) or (replay.get("run_id") != run or replay.get("verdict") != verdict
            or replay.get("verdict_matches") is not True or replay.get("evidence_count") != count
            or replay.get("reason_code") != reason):
        raise ValueError()


def reproduction(doc, run):
    # Old browser downloads omit the verification contract. Never promote their verdict.
    policy = doc["policy"]
    rows = [ResourceEvidence.model_validate(e) for e in doc["evidence"]]
    if (policy["contract_version"] != "operator-resource-v1" or policy["scenario_id"] != "operator-resource-http"
            or policy["target_id"] != "lab-web" or doc["status"] not in reader.FINAL
            or not 1 <= len(rows) <= 11 or any(e.run_id != run for e in rows)
            or doc["transport"] not in ("function", "mcp") or doc["verdict"] not in reader.EXPLANATIONS):
        raise ValueError()
    reconcile(doc["replay"], run, doc["verdict"], len(rows), doc["reason_code"])
    meta = reader.metadata({**doc, "target_id": "lab-web", "scenario_id": policy["scenario_id"],
                            "provider_mode": policy["provider"], "tool_transport": doc["transport"],
                            "limits_used": doc["usage"]}, None, rows, policy["contract_version"])
    return dict(**meta, run=run, label="가져온 재현 보고서", state="withheld", verdict="INCONCLUSIVE",
                reason_code="MISSING_VERIFICATION_CONTRACT", environment=None,
                detail="원래 판정과 내보낸 재판정만 일치합니다. 계약이 없어 현재 검증기로 재판정할 수 없습니다.",
                evidence=[dict(id=e.evidence_id, request_key=digest(e.request_id), operation=e.operation,
                               status=e.status_code, cross=False) for e in rows])


def project(files, run):
    if "reproduction" in files:
        item = reproduction(files["reproduction"], run)
    else:
        item = reader.read_result(None, "가져온 평가", run, files)
        if item["state"] != "consistent":
            raise ValueError()
    if "replay" in files:
        reconcile(files["replay"], run, item["original"], item["count"], item["reason_code"])
    if (item["provider"] not in ("openai", "mock") or item["transport"] not in ("mcp", "function")
            or item["target"] != "lab-web" or not re.fullmatch(r"[\w./-]{1,96}", item["criteria"])
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", item["policy"] or "none")
            or len(set(e["id"] for e in item["evidence"])) != item["count"]
            or any(not re.fullmatch(r"(?:ev_)?[0-9a-f]{32,64}", e["id"]) for e in item["evidence"])):
        raise ValueError()
    return item


def defense(text):
    lines = text.splitlines()
    if not lines or len(lines) > 50000:
        raise ValueError()
    for i, line in enumerate(lines, 1):
        obj = parse_object(line)
        allowed = {"type", "id", "time", "run_id", "request_id", "evidence_id", "device"}
        allowed.update({"account", "result"} if obj.get("type") == "auth"
                       else {"action", "src_ip", "dst_port", "bytes_sent"})
        if obj.keys() - allowed:
            raise ValueError()
        parse_event(line, i)
        for key in ("id", "account", "device", "run_id", "request_id", "evidence_id"):
            if key in obj and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", obj[key]):
                raise ValueError()
        check_values(obj)


def inspect(batch, library):
    if not isinstance(batch, list) or not 1 <= len(batch) <= 64:
        raise HTTPException(422, "BATCH_SIZE")
    existing = reader.sources(library)
    with library.repo._connect() as db:
        known = {(resource if result else "log:" + checksum): checksum for resource, checksum, result
                 in db.execute("SELECT resource,digest,projection FROM lab_imports WHERE owner_id=?", (library.owner,))}
    rows, pending, seen = [], [], set()
    for index, entry in enumerate(batch):
        row = {"index": index, "status": "invalid"}
        rows.append(row)
        try:
            if not isinstance(entry, dict) or not all(isinstance(v, str) for v in entry.values()):
                continue
            if set(entry) == {"log"}:
                defense(entry["log"])
                key = "log:" + digest(entry["log"])
                row.update(kind="log", count=len(entry["log"].splitlines()))
                item = None
                checksum = key[4:]
            else:
                if not entry or entry.keys() - FILES:
                    continue
                files = {k: DECODER.decode(v.strip()) for k, v in entry.items()}
                check_values(files)
                if "reproduction" in files and set(files) - {"replay", "reproduction"}:
                    continue
                report = files.get("report") or files.get("reproduction")
                if not report:
                    row["status"] = "missing_report"
                    continue
                key = report["run_id"]
                if not reader.RUN.fullmatch(key):
                    continue
                row.update(run=key, kind="assessment")
                evidence = files.get("evidence", report.get("evidence"))
                if (not evidence or ("report" in files and len(evidence) != len(report["evidence_ids"]))
                        or (report.get("status") == "COMPLETED" and report.get("schema_version") == "operator-report-v1"
                            and len(evidence) != 11)):
                    row["status"] = "missing_evidence"
                    continue
                if report.get("schema_version") == "operator-report-v1" and "contract" not in files:
                    row["status"] = "missing_contract"
                    continue
                row["status"] = "verification_failed"
                item = project(files, key)
                row.update(verdict=item["verdict"], original=item["original"], count=item["count"],
                           state=item["state"], reason=item["reason_code"])
                checksum = fingerprint({k: v for k, v in files.items() if k != "replay"})
            if key in seen:
                row["status"] = "repeated"
            elif key in existing:
                root, _ = existing[key]
                local = {k: reader.read_json(root, key, n) for k, n in [
                    ("report", "report.json"), ("evidence", "evidence.json"),
                    ("contract", "verification_contract.json")] if k in files}
                row["status"] = "duplicate" if fingerprint(local) == checksum else "conflict"
            elif key in known:
                row["status"] = "duplicate" if known[key] == checksum else "conflict"
            else:
                row["status"] = "ready"
                pending.append((row, key, checksum, item, entry.get("log")))
            seen.add(key)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError, RecursionError):
            continue
    return dict(rows=rows, ready=len(pending), digest=fingerprint([library.owner, batch, rows]),
                allowed=bool(pending) and all(r["status"] in ("ready", "duplicate") for r in rows)), pending


def publish(library, batch, expected=None):
    preview, pending = inspect(batch, library)
    if expected is None:
        return preview
    if not preview["allowed"] or expected != preview["digest"]:
        raise HTTPException(409, "IMPORT_CHANGED")
    repo = library.repo
    key, at = secrets.token_hex(12), utc_now()
    with tempfile.TemporaryDirectory() as tmp, repo._write_lock, repo._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for row, resource, checksum, item, log in pending:
            if log is not None:
                path = Path(tmp) / "redacted.jsonl"
                path.write_text(log, encoding="utf-8")
                out = analyze(repo, library.owner, path, "lab", transaction=db)
                if out["status"] != "completed" or out["summary"]["excluded"]:
                    raise HTTPException(409, "INVALID_DEFENSE_LOG")
                resource = out["analysis_id"]
                row["analysis"] = resource
            db.execute("INSERT INTO lab_imports VALUES(?,?,?,?,?,?)",
                       (library.owner, resource, checksum, key, at, json.dumps(item) if item else None))
            row["status"] = "imported"
    return dict(rows=preview["rows"], batch=key, imported=len(pending))


def attach(router, service, owner, write_owner):
    @router.get("/imports")
    def history(user: str = Depends(owner)):
        with service.investigations.repo._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT batch,resource,created_at FROM lab_imports WHERE owner_id=? ORDER BY rowid DESC LIMIT 100",
                (user,))]

    @router.post("/imports/{action}")
    async def submit(action: str, request: Request, user: str = Depends(write_owner)):
        if action not in ("preview", "commit"):
            raise HTTPException(404)
        data = bytearray()
        async for block in request.stream():
            if len(data) + len(block) > MAX_BYTES:
                raise HTTPException(413, "IMPORT_LIMIT")
            data.extend(block)
        try:
            payload = parse_object(data.decode("utf-8"))
            required = {"batch", "digest"} if action == "commit" else {"batch"}
            if set(payload) != required or not isinstance(payload.get("digest", ""), str):
                raise ValueError()
            return await run_in_threadpool(publish, service.library(user), payload["batch"], payload.get("digest"))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "IMPORT_CHANGED") from None
        except (ValueError, RecursionError, OverflowError, TypeError):
            raise HTTPException(422, "INVALID_EXPORT") from None
