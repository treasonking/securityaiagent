"""Bounded reads shared by the dashboard, the assistant and privacy-safe exports."""
from collections import Counter
from datetime import datetime, timedelta
import json
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from controller.network import alerts, cases


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    period: Literal["today", "24h", "week", "custom", "case"] = "today"
    nature: Literal["actual","synthetic"] = "actual"
    start: int | None = Field(None, ge=86400, le=4102444800)
    end: int | None = Field(None, ge=86400, le=4102444800)
    case_id: str | None = Field(None, pattern=cases.CASE_PATTERN)

    @model_validator(mode="after")
    def check(self):
        if self.period=="custom":
            if not self.start or not self.end or not 0 < self.end-self.start <= 90*86400:
                raise ValueError("range")
        elif self.start is not None or self.end is not None:
            raise ValueError("unexpected range")
        if bool(self.case_id) != (self.period=="case"):
            raise ValueError("case")
        return self

    def bounds(self, now):
        if self.period=="custom":
            if self.end > now+1:
                raise HTTPException(422,"종료 시각을 현재 이하로 지정하세요.")
            return self.start,self.end,self.start-(self.end-self.start),self.start
        if self.period=="today":
            local = datetime.fromtimestamp(now)
            today = local.replace(hour=0,minute=0,second=0,microsecond=0)
            return (int(today.timestamp()),now+1,int((today-timedelta(days=1)).timestamp()),
                    int((local-timedelta(days=1)).timestamp())+1)
        span=(7 if self.period=="week" else 1)*86400
        return now+1-span,now+1,now+1-2*span,now+1-span


def stamp(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def series(db,a,b,nature):
    events,fails = db.execute("""SELECT count(*),coalesce(sum(e.kind='auth' AND e.action='failure'),0) FROM net_events e JOIN net_sources s ON e.source_id=s.id
        WHERE e.stamp>=? AND e.stamp<? AND s.nature=?""",(a*10**6,b*10**6,nature)).fetchone()
    data=dict(events=events, failures=fails)
    if nature=="actual":
        samples,tx,rx=db.execute("""SELECT count(DISTINCT minute),sum(tx),sum(rx) FROM net_traffic
            WHERE main=1 AND minute>=? AND minute<?""",(a,b)).fetchone()
        data.update(minutes=samples,tx=tx,rx=rx)
    else:
        data.update(minutes=0,tx=None,rx=None)
    data["exclusions"]=db.execute("""SELECT count(*) FROM net_excluded e JOIN net_sources s ON e.source_id=s.id
        WHERE e.at>=? AND e.at<? AND s.nature=?""",(a,b,nature)).fetchone()[0]
    return data


def project(db,owner,window,now=None,*,interval=None):
    """One transaction. Do not join event counts to many-to-many identities."""
    now=int(time.time()) if now is None else now
    if not db.in_transaction:
        db.execute("BEGIN")
    nature=window.nature
    if window.case_id:
        c=cases.details(db,window.case_id)
        if c["nature"]!=nature:
            raise HTTPException(409,"사건 자료 종류가 다릅니다.")
        return dict(nature=nature,start=c["first_at"],end=c["last_at"]+1,case=c)
    a,b,pa,pb=interval.bounds if interval else window.bounds(now)
    current=series(db,a,b,nature)
    previous=series(db,pa,pb,nature)
    args=(nature,a,b)
    groups=db.execute("""SELECT type,count(*) AS n,sum(status='open') AS remaining
        FROM net_alerts WHERE nature=? AND last_at>=? AND last_at<? GROUP BY type ORDER BY n DESC,type""",args).fetchall()
    levels=Counter()
    kinds=[]
    for kind,n,pending in groups:
        levels[cases.level(kind)]+=n
        kinds.append(dict(kind=kind,count=n,open=pending,title=alerts.TYPES[kind][0]))
    timeline=[dict(r,title=alerts.TYPES[r["type"]][0]) for r in db.execute("""SELECT id,type,last_at,status,asset_id
        FROM net_alerts WHERE nature=? AND last_at>=? AND last_at<? ORDER BY last_at DESC,id LIMIT 100""",args)]
    for r in timeline:
        r["severity"]=cases.level(r["type"])
    # Dedicated drill-downs cannot rely on a sample of the last 20 mixed log rows.
    failures=[dict(r) for r in db.execute("""SELECT e.id,e.stamp/1000000 AS at FROM net_events e
        JOIN net_sources s ON e.source_id=s.id WHERE s.nature=? AND e.stamp>=? AND e.stamp<?
        AND e.kind='auth' AND e.action='failure' ORDER BY e.stamp DESC,e.id DESC LIMIT 20""",
        (nature,a*10**6,b*10**6))]
    logs=[dict(r) for r in db.execute("""SELECT e.id,e.stamp/1000000 AS at,e.kind,e.action FROM net_events e
        JOIN net_sources s ON e.source_id=s.id WHERE s.nature=? AND e.stamp>=? AND e.stamp<?
        ORDER BY e.stamp DESC,e.id DESC LIMIT 20""",(nature,a*10**6,b*10**6))]
    for row in logs:
        row["label"]=" ".join(alerts.WORDS.get(row[k],"기타") for k in ("kind","action") if row[k])
    inventory=db.execute("""WITH known AS (SELECT asset_id,min(CASE WHEN source<>'manual' THEN first_seen END) AS seen FROM net_asset_sources
        WHERE nature=? GROUP BY asset_id) SELECT count(*),coalesce(sum(managed),0),coalesce(sum(note<>''),0),
        coalesce(sum(first_seen IS NOT NULL AND seen>=? AND seen<?),0) FROM known JOIN net_assets ON id=asset_id""",args).fetchone()
    fresh=[dict(r) for r in db.execute("""SELECT asset_id AS id,min(s.first_seen) AS at
        FROM net_asset_sources s JOIN net_assets n ON s.asset_id=n.id
        WHERE s.nature=? AND s.source<>'manual' AND n.first_seen IS NOT NULL
        GROUP BY asset_id HAVING min(s.first_seen)>=? AND min(s.first_seen)<?
        ORDER BY at DESC,asset_id LIMIT 20""",args)]
    tags=Counter()
    for note, in db.execute("""SELECT note FROM net_assets WHERE note<>'' AND id IN
                          (SELECT asset_id FROM net_asset_sources WHERE nature=?)""",(nature,)):
        tags.update(tag for tag in ("백업","점검","교체","업데이트","출장") if tag in note)
    reviews=db.execute("""SELECT count(*) FROM net_review_history r JOIN net_alerts a ON r.alert_id=a.id
                    WHERE a.nature=? AND r.at>=? AND r.at<?""",args).fetchone()[0]
    sources=db.execute("""SELECT count(*),coalesce(sum(state='running'),0),coalesce(sum(error IS NOT NULL),0)
                        FROM net_sources WHERE nature=?""",(nature,)).fetchone()
    items=[dict(r) for r in db.execute("""SELECT id,kind,status,severity,first_at,last_at,alert_id,proof
        FROM net_cases WHERE nature=? AND last_at>=? AND last_at<? ORDER BY last_at DESC,id""",args)]
    for item in items:
        item["proof"]=json.loads(item["proof"])
    pending=[dict(r) for r in db.execute("""SELECT id,kind,severity,status,last_at FROM net_cases
        WHERE nature=? AND status NOT IN ('normal','resolved')
        ORDER BY CASE severity WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,last_at DESC,id""",(nature,))]
    # Offline files have no reliable monitoring source type. Report as a separate dataset.
    uploaded=db.execute("""SELECT count(*),coalesce(sum(json_extract(summary_json,'$.summary.alerts')),0)
        FROM log_analyses WHERE owner_id=?""",(owner,)).fetchone()
    saved=[dict(r) for r in db.execute("""SELECT id,created_at,json_extract(result_json,'$.status') status,
            json_extract(result_json,'$.method') method,json_array_length(result_json,'$.steps') reads
        FROM agent_results WHERE owner_id=? ORDER BY created_at DESC,rowid DESC LIMIT 5""",(owner,))]
    # Interpret only structured source categories from saved results. Never echo old answers or prompts.
    categories=Counter()
    for entry in saved:
        names={r[0] for r in db.execute("""SELECT json_extract(value,'$.name')
              FROM agent_results,json_each(result_json,'$.steps')
              WHERE agent_results.id=? AND owner_id=? AND json_each.type='object'""",(entry["id"],owner))}
        for label,keys in (("기간·사건",{"period_observation"}),("장비",{"list_managed_assets"}),
                           ("네트워크",{"get_traffic_summary","list_monitoring_alerts","get_monitor_health","get_local_network_summary"}),
                           ("로그",{"list_network_alerts","correlate_saved_observations"}),
                           ("평가",{"get_regression_results","get_security_review_summary"})):
            if names & keys:
                categories[label]+=1
    delta=None
    if current["minutes"]>=5 and previous["minutes"]>=5:
        delta=round(current["tx"]/current["minutes"]-previous["tx"]/previous["minutes"])
    return dict(nature=nature,start=a,end=b,previous_start=pa,previous_end=pb,current=current,previous=previous,
                delta=delta,first_seen=fresh,auth_failures=failures,logs=list(reversed(logs)),levels={k:levels[k] for k in cases.LEVELS},kinds=kinds,reviews=reviews,
                sources=list(sources),inventory=list(inventory),tags=dict(tags),timeline=list(reversed(timeline)),
                cases=items,pending=pending,uploaded=list(uploaded),saved=saved,categories=dict(categories),
                gaps=sum(r["count"] for r in kinds if r["kind"] in ("data_gap","collection_stopped")))


def label(d):
    return ("합성 자료" if d["nature"]=="synthetic" else "실제 자료") + " · " + stamp(d["start"]) + " ~ " + stamp(d["end"]) + " 미만"


def traffic(d):
    v=d["current"]
    if d["nature"]=="synthetic":
        return "합성 자료에는 이 PC의 실제 트래픽을 포함하지 않습니다."
    if not v["minutes"]:
        return "PC 송수신 표본 없음. 앱을 실행하고 기본 연결의 분 단위 수집을 기다리세요."
    delta=d["delta"]
    comparison="비교 표본 부족" if delta is None else f"비교 구간 대비 분당 송신 변화 {delta:+,}바이트"
    return f"이 PC의 기록된 {v['minutes']}분 합계 수신 {v['rx']:,}바이트, 송신 {v['tx']:,}바이트 · {comparison}"


def summary(d):
    cur,prev=d["current"],d["previous"]
    observation=(f"관측 로그 {cur['events']}건 중 인증 실패 {cur['failures']}건" if cur["events"]
                 else "관측 로그 없음. 수집 폴더와 수집 상태를 확인하세요.")
    prior=(f"비교 구간 로그 {prev['events']}건, 인증 실패 {prev['failures']}건" if prev["events"] else "비교 구간 로그 없음")
    return f"{observation} · {prior} · 마지막 관측 기준 경보 {sum(d['levels'].values())}건 · 검토 기록 {d['reviews']}건"


def missing(d):
    cur=d["current"]
    notes=[f"누락·중단 경보 {d['gaps']}건, 제외 행 {cur['exclusions']}건"]
    if not cur["events"]:
        notes.append("로그가 없어 발생 여부를 확인할 수 없습니다.")
    if d["nature"]=="actual" and cur["minutes"] < (d["end"]-d["start"])//60:
        notes.append("이 PC의 분 단위 표본이 전체 구간을 덮지 않습니다.")
    notes.append("기록 부재만으로 정상이나 탐지 실패를 판단할 수 없습니다.")
    return " · ".join(notes)


def advice(d):
    if d.get("case"):
        return alerts.TYPES[d["case"]["kind"]][1]
    rows=sorted((r for r in d["kinds"] if r["open"]),
                key=lambda r:(list(cases.LEVELS).index(cases.level(r["kind"])),-r["open"]))
    return " → ".join(r["title"]+" · "+alerts.TYPES[r["kind"]][1] for r in rows[:3]) or "수집 상태와 선택한 기간의 로그 범위를 확인하세요."
