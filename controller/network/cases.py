"""Operator-owned incidents. Links are reversible and never merge observations."""
import json
import time
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator

from controller.network import alerts

SCHEMA = """
CREATE TABLE IF NOT EXISTS net_cases(
 id TEXT PRIMARY KEY, alert_id TEXT NOT NULL UNIQUE, asset_id TEXT, source_id TEXT,
 nature TEXT NOT NULL, kind TEXT NOT NULL, first_at INTEGER NOT NULL, last_at INTEGER NOT NULL,
 title TEXT NOT NULL, description TEXT NOT NULL, severity TEXT NOT NULL, status TEXT NOT NULL,
 note TEXT NOT NULL, proof TEXT NOT NULL, summary TEXT, revision INTEGER NOT NULL, changed INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS net_case_range ON net_cases(last_at);
CREATE TABLE IF NOT EXISTS net_case_history(
 case_id TEXT NOT NULL REFERENCES net_cases, revision INTEGER NOT NULL, at INTEGER NOT NULL,
 action TEXT NOT NULL, changes TEXT NOT NULL, PRIMARY KEY(case_id,revision)
);
CREATE TABLE IF NOT EXISTS net_case_links(
 left_id TEXT NOT NULL REFERENCES net_cases, right_id TEXT NOT NULL REFERENCES net_cases,
 PRIMARY KEY(left_id,right_id), CHECK(left_id < right_id)
);
CREATE TABLE IF NOT EXISTS net_review_history(
 id INTEGER PRIMARY KEY, alert_id TEXT NOT NULL, at INTEGER NOT NULL, status TEXT NOT NULL, annotated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS net_review_time ON net_review_history(at);
"""
STATES = dict(new="신규", reviewing="검토 중", check="확인 필요", normal="정상 활동", resolved="해결 완료", held="판단 보류")
LEVELS = dict(high="높음", medium="보통", low="낮음")
CASE_PATTERN = r"^inc_[a-f0-9]{16}$"
CaseId = Annotated[str, Path(pattern=CASE_PATTERN)]


def level(kind):
    if kind in ("auth_success", "data_gap", "collection_stopped"):
        return "high"
    return "low" if kind in ("new_asset", "asset_unseen") else "medium"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Create(Strict):
    alert_id: str = Field(pattern=r"^alr_[a-f0-9]{16}$")


class Edit(Strict):
    revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=2000)
    note: str = Field(max_length=3000)
    severity: Literal["high", "medium", "low"]
    status: Literal["new", "reviewing", "check", "normal", "resolved", "held"]

    @field_validator("title", "description", "note")
    @classmethod
    def cleaned(cls, value, info):
        text = value.strip().replace("\r\n", "\n")
        if (info.field_name == "title" and (not text or "\n" in text)) or not all(
                line.isprintable() for line in text.split("\n")):
            raise ValueError("invalid text")
        return text


class Link(Strict):
    revision: int = Field(ge=1)
    other: str = Field(pattern=CASE_PATTERN)
    linked: bool


def get(db, key, version=None):
    row = db.execute("SELECT * FROM net_cases WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "사건을 찾을 수 없습니다.")
    if version is not None and row["revision"] != version:
        raise HTTPException(409, "다른 화면에서 변경했습니다. 최신 사건을 다시 열어 주세요.")
    return row


def record(db, key, action, changes):
    now = int(time.time())
    db.execute("UPDATE net_cases SET revision=revision+1, changed=? WHERE id=?", (now,key))
    db.execute("INSERT INTO net_case_history SELECT id,revision,changed,?,? FROM net_cases WHERE id=?",
               (action, json.dumps(changes, ensure_ascii=False), key))


def related(db, key):
    return [r[0] for r in db.execute("""SELECT CASE WHEN left_id=? THEN right_id ELSE left_id END
        FROM net_case_links WHERE left_id=? OR right_id=? ORDER BY 1""", (key,key,key))]


def details(db, key):
    row = dict(get(db,key))
    row["proof"] = json.loads(row["proof"])
    row["linked"] = related(db,key)
    row["history"] = [dict(r,changes=json.loads(r["changes"])) for r in db.execute(
        "SELECT * FROM net_case_history WHERE case_id=? ORDER BY revision DESC", (key,))]
    row["suggested"] = []
    for r in db.execute("""SELECT id,asset_id,source_id,first_at,last_at FROM net_cases
          WHERE id<>:id AND nature=:nature AND (asset_id=:asset_id OR source_id=:source_id)
          AND last_at>=:first_at-900 AND first_at<=:last_at+900 ORDER BY last_at DESC LIMIT 50""", row):
        if r["id"] not in row["linked"]:
            reasons = [label for k,label in (("asset_id","같은 장비"),("source_id","같은 출처"))
                       if r[k] and r[k]==row[k]]
            row["suggested"].append(dict(id=r["id"], reasons=reasons+["관측 간격 15분 이내"]))
    return row


def attach(router, store, owner, write_owner):
    from controller.network.store import new_id

    @router.get("/cases")
    def cases(user: str = Depends(owner)):
        with store.read() as db:
            return [dict(r) for r in db.execute("""SELECT id,title,nature,status,severity,changed,alert_id,last_at
                                  FROM net_cases ORDER BY changed DESC,id""")]

    @router.get("/cases/{key}")
    def detail(key: CaseId, user: str = Depends(owner)):
        with store.read() as db:
            db.execute("BEGIN")
            return details(db,key)

    @router.post("/cases")
    def create(data: Create, user: str = Depends(write_owner)):
        with store.write() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT id FROM net_cases WHERE alert_id=?", (data.alert_id,)).fetchone()
            if found:
                return details(db,found[0])
            r = db.execute("SELECT * FROM net_alerts WHERE id=?", (data.alert_id,)).fetchone()
            if not r:
                raise HTTPException(404,"경보를 찾을 수 없습니다.")
            key = new_id("inc")
            item = alerts.view(r)
            proof = dict(count=item["evidence_count"], repeats=r["count"], status=r["status"],
                         events=[{k:e[k] for k in ("event","at") if type(e.get(k)) is int}
                                 for e in item["evidence"][:20]])
            db.execute("""INSERT INTO net_cases VALUES (?,?,?,?,?,?,?,?,?,?,?,'new','',?,NULL,0,0)""",
                       (key,r["id"],r["asset_id"],r["source_id"],r["nature"],r["type"],r["first_at"],r["last_at"],
                        item["title"],item["plain"],level(r["type"]),json.dumps(proof)))
            record(db,key,"경보 등록",{"alert":data.alert_id,"status":"new"})
            return details(db,key)

    @router.post("/cases/{key}/edit")
    def edit(key: CaseId, data: Edit, user: str = Depends(write_owner)):
        with store.write() as db:
            db.execute("BEGIN IMMEDIATE")
            old = get(db,key,data.revision)
            changed = {k:[old[k],v] for k,v in data.model_dump(exclude={"revision"}).items() if old[k]!=v}
            if changed:
                db.execute("""UPDATE net_cases SET title=?,description=?,note=?,severity=?,status=? WHERE id=?""",
                           (data.title,data.description,data.note,data.severity,data.status,key))
                record(db,key,"수정",changed)
            return details(db,key)

    @router.post("/cases/{key}/link")
    def link(key: CaseId, data: Link, user: str = Depends(write_owner)):
        with store.write() as db:
            db.execute("BEGIN IMMEDIATE")
            a = get(db,key,data.revision)
            b = get(db,data.other)
            if key == data.other or a["nature"] != b["nature"]:
                raise HTTPException(422,"서로 다른 사건이며 자료 종류가 같아야 합니다.")
            pair = sorted((key,data.other))
            sql = ("INSERT OR IGNORE INTO net_case_links VALUES (?,?)" if data.linked else
                   "DELETE FROM net_case_links WHERE left_id=? AND right_id=?")
            if db.execute(sql,pair).rowcount:
                for x,y in (pair,pair[::-1]):
                    record(db,x,"연결" if data.linked else "분리",{"other":y})
            return details(db,key)


def save_summary(store, owner, job_id, data):
    """Only a completed, server-validated job for the current case revision may be attached."""
    from common.schemas import utc_now
    answer = data["answer"]
    key = answer["case_id"]
    if data["status"]!="done" or answer.get("hypothesis"):
        raise HTTPException(409,"확인 가능한 요약만 사건에 저장할 수 있습니다.")
    with store.write() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM agent_results WHERE id=? AND owner_id=?",(job_id,owner)).fetchone():
            return
        get(db,key,answer["case_revision"])
        db.execute("INSERT INTO agent_results VALUES (?,?,?,?)",
                   (job_id,owner,utc_now(),json.dumps(data,ensure_ascii=False)))
        summary=answer["text"] or "\n".join(" · ".join(pair) for pair in answer["rows"])
        db.execute("UPDATE net_cases SET summary=? WHERE id=?",(summary,key))
        record(db,key,"AI 요약 저장",{"method":data["method"]})
