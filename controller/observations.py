"""Minimal read-only joins. Time or a shared device alone never establishes a link."""
from datetime import UTC, datetime
from hashlib import sha256
import json

from offline_detection.records import parse_event, parse_object, EPOCH, SECOND


def digest(value):
    return sha256(value.encode()).hexdigest() if isinstance(value, str) and value else None


def index(path):
    # Bind metadata to the same accepted event shape as the detector. Discard
    # every occurrence of a duplicate, even when only extension fields differ.
    seen = {}
    with path.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            try:
                text = raw.decode("utf-8-sig" if line == 1 else "utf-8")
                _, eid, stamp, *_ = parse_event(text, line)
                obj = parse_object(text)
            except (ValueError, UnicodeError, OverflowError):
                continue
            key = digest(eid)
            if key in seen:
                seen[key] = None
                continue
            links = []
            for name in ("run_id", "evidence_id", "request_id"):
                links.append(digest(obj[name]) or "invalid" if name in obj else None)
            seen[key] = (key, stamp, *links, digest(obj.get("device")), obj["type"])
    yield from (row for row in seen.values() if row)


def micros(value):
    delta = value.astimezone(UTC) - EPOCH
    return (delta.days * 86400 + delta.seconds) * SECOND + delta.microseconds


def correlate(repo, owner, analysis_id, item, start, end):
    out = dict(status="NO_ANALYSIS", observed=None, alerted=None, events=0, alerts=[],
               matches=[], conflicts=0, in_window=0, devices=0, excluded=0,
               coverage="로그 미선택 · 탐지 성능을 판단할 수 없습니다.")
    if not analysis_id:
        return out
    with repo._connect() as db:
        record = db.execute("SELECT summary_json FROM log_analyses WHERE owner_id=? AND analysis_id=?",
                            (owner, analysis_id)).fetchone()
        if not record:
            raise KeyError("analysis")
        summary = json.loads(record[0])
        out.update(excluded=summary["summary"]["excluded"], analysis=analysis_id,
                   start=start.isoformat(), end=end.isoformat())
        if not summary.get("indexed"):
            return dict(out, status="NO_INDEX", coverage="기존 이력에 연결용 식별자가 없습니다. 원본이 있으면 다시 분석하세요.")
        if summary["status"] != "completed":
            return dict(out, status="INVALID", coverage="유효한 로그가 없습니다.")
        if item["state"] != "consistent":
            return dict(out, status="UNVERIFIED", coverage="평가 근거가 일치하지 않아 연결하지 않았습니다.")
        run = digest(item["run"])
        evidence = {digest(row["id"]): row for row in item["evidence"]}
        requests = {row["request_key"]: row for row in item["evidence"] if row.get("request_key")}
        base = micros(datetime.fromisoformat(item["started"]))
        matched, devices = set(), set()
        rows = db.execute("""SELECT * FROM log_observations WHERE analysis_id=? AND stamp BETWEEN ? AND ?
                             ORDER BY stamp, event_key""", (analysis_id, micros(start), micros(end)))
        for row in rows:
            out["in_window"] += 1
            event, stamp, rid, eid, req, device, kind = tuple(row)[1:]
            refs = [m.get(k) for m, k in ((evidence, eid), (requests, req)) if k]
            own = evidence.get(event) or requests.get(event)
            if own:
                refs.append(own)
            if ((rid and rid != run) or any(r is None for r in refs)
                    or len({r["id"] for r in refs if r}) > 1):
                out["conflicts"] += 1
                continue
            if not refs and rid != run:
                continue
            if device:
                devices.add(device)
            matched.add(event)
            if len(out["matches"]) < 20:
                out["matches"].append(dict(ref=event[:12], kind=kind, device=device[:10] if device else None,
                                           via="실행 ID" if not refs else "증거·요청 참조",
                                           evidence=refs[0]["id"] if refs else None,
                                           delta_ms=round((stamp-base)/1000, 3)))
        if not matched:
            return dict(out, status="NO_LINK" if out["in_window"] else "NO_DATA",
                        coverage="일치하는 식별자 없음 · 탐지 실패 여부 미확인" if out["in_window"]
                        else "지정 구간에 연결 가능한 로그 없음 · 수집 누락 여부 미확인")
        for row in db.execute("""SELECT number,ids_json FROM log_evidence_pages
                                WHERE analysis_id=? AND section='alerts' ORDER BY number,page""", (analysis_id,)):
            if any(digest(key) in matched for key in json.loads(row[1])) and row[0] not in out["alerts"]:
                out["alerts"].append(row[0])
        return dict(out, events=len(matched), observed=True, alerted=bool(out["alerts"]), devices=len(devices),
                    status="ALERT" if out["alerts"] else "OBSERVED",
                    coverage="제공된 로그에서 일치한 이벤트만 집계했습니다. 장비와 시각은 보조 정보이며 수집 완전성은 알 수 없습니다.")
