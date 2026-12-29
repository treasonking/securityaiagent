"""Comparison of stored inventory and new observations. An alert is a reason to look, never a verdict."""
from contextlib import closing
from datetime import UTC, datetime
from itertools import groupby
import json
from operator import itemgetter
import sqlite3
import time

from controller.network.store import new_id
from offline_detection.engine import denied_ports, finding, login_after_failures, outbound_spike
from offline_detection.records import SECOND
from offline_detection.window import Window

TYPES = {
    "new_asset": ("신규 관측 장비", "자산 담당자에게 장비를 확인하고, 아는 장비면 신뢰 장비로 등록하세요. 신규 관측만으로 악성으로 볼 수 없습니다."),
    "identity_change": ("자산 식별 정보 변경", "DHCP 재할당이나 장비 교체 이력을 확인하고 실제 장비의 주소와 대조하세요."),
    "traffic_increase": ("송수신량 증가", "백업, 업데이트 등 예정된 작업과 대조하고 해당 시간대의 연결 대상을 확인하세요."),
    "auth_failures": ("반복 인증 실패", "계정 사용자에게 시도 여부를 확인하고 계정 잠금 정책과 접속 위치를 점검하세요."),
    "auth_success": ("반복 인증 실패 후 로그인 성공", "본인 로그인인지 확인하고 접속 기기와 다중 인증 기록을 대조하세요."),
    "deny_increase": ("방화벽 거절 증가", "허용된 점검 일정이나 잘못된 설정이 있는지 확인하고 거절 정책을 유지하세요."),
    "asset_unseen": ("관리 자산 장시간 미관측", "수집 범위와 장비의 사용 일정을 확인하세요. 미관측은 오프라인을 뜻하지 않습니다."),
    "collection_stopped": ("로그 수집 중단", "로그 폴더와 기록 장비의 상태, 내보내기 일정을 확인하세요."),
    "data_gap": ("관측 자료 누락", "원본 로그의 보존 여부와 형식을 확인하고, 누락 구간은 판단에서 제외하세요."),
}
KEEP = 20
BURST = 20


def clock(seconds):
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def raise_alert(db, kind, subject, signature, first, last, now, *, observed, criteria, plain, reason="",
                evidence=(), total=0, asset=None, source=None, nature="actual", cooldown=3600):
    """Create one row, or extend the row that already covers this subject. Returns the id when created."""
    detail = dict(observed=observed, criteria=criteria, plain=plain, reason=reason,
                  evidence=list(evidence), evidence_count=total or len(evidence))
    old = db.execute("SELECT * FROM net_alerts WHERE type=? AND subject=? AND nature=? AND first_at-?<=? AND last_at+?>=? "
                     "ORDER BY last_at DESC LIMIT 1", (kind, subject, nature, cooldown, last, cooldown, first)).fetchone()
    if old:
        if old["signature"] == signature:
            # The same bucket or window grew. Refresh the measurement without counting a new occurrence.
            if last >= old["last_at"]:
                db.execute("UPDATE net_alerts SET last_at=?, detail=? WHERE id=?",
                           (last, json.dumps(detail, ensure_ascii=False), old["id"]))
            return None
        newer = last >= old["last_at"]
        db.execute("UPDATE net_alerts SET count=count+1, first_at=min(first_at,?), last_at=max(last_at,?), signature=?, "
                   "detail=? WHERE id=?", (first, last, signature if newer else old["signature"],
                                           json.dumps(detail, ensure_ascii=False) if newer else old["detail"], old["id"]))
        return None
    alert = new_id("alr")
    db.execute("INSERT INTO net_alerts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'open','')",
               (alert, kind, subject, signature, asset, source, nature, first, last, now, 1,
                json.dumps(detail, ensure_ascii=False)))
    return alert


def gap(db, source, now, item, observed, criteria):
    raise_alert(db, "data_gap", f"{source['id']}:{item}", str(now), now, now, now,
                observed=f"{item} · {observed}", criteria=criteria, plain=observed, source=source["id"],
                nature=source["nature"], evidence=[dict(at=now, text=f"{source['name']} · {item}")])


def news(db, source, items, now, *, cooldown=3600):
    """Discovery and identity changes found while events were attached to assets."""
    fresh = [item for item in items if item["type"] == "new_asset"]
    for item in fresh[:BURST]:
        name, note = describe(db, item["asset"])
        raise_alert(db, "new_asset", item["asset"], item["asset"], item["stamp"], item["stamp"], now,
                    observed=f"{name} · {note}", criteria="저장된 자산 목록에서 일치하는 식별 정보를 찾지 못함",
                    plain="자산 목록에 없던 장비가 처음 관측됨", reason="악성 여부는 판단하지 않았습니다.",
                    evidence=latest(db, item["asset"]), asset=item["asset"], source=source["id"], nature=source["nature"])
    if len(fresh) > BURST:
        rest = len(fresh) - BURST
        raise_alert(db, "new_asset", source["id"] + ":burst", str(now), now, now, now,
                    observed=f"개별 표시한 {BURST}대 외에 {rest}대가 더 관측됨", criteria=f"한 묶음에서 개별 경보 {BURST}건 초과",
                    plain=f"한 번에 신규 장비 {len(fresh)}대 관측", reason="Assets의 미확인 장비 목록에서 전체를 확인하세요.",
                    source=source["id"], nature=source["nature"])
    labels = {"ip": "IP 주소", "mac": "MAC 주소", "host": "호스트 이름"}
    for item in items:
        if item["type"] != "identity_change":
            continue
        name, _ = describe(db, item["asset"])
        raise_alert(db, "identity_change", item["asset"] + ":" + item["kind"], f"{item['before']}>{item['after']}",
                    item["stamp"], item["stamp"], now, observed=f"{name} · {labels[item['kind']]} {item['before']} → {item['after']}",
                    criteria="같은 자료 출처에서 이전에 기록한 값과 다름" if item["kind"] != "mac" else "같은 IP 주소가 다른 MAC 주소와 함께 관측됨",
                    plain=f"기존 자산의 {labels[item['kind']]} 변경", evidence=latest(db, item.get("other") or item["asset"]),
                    asset=item["asset"], source=source["id"], nature=source["nature"], cooldown=cooldown)


def describe(db, asset):
    row = db.execute("SELECT name FROM net_assets WHERE id=?", (asset,)).fetchone()
    found = db.execute("SELECT kind,value FROM net_identities WHERE asset_id=? AND current=1 AND kind IN ('ip','mac') "
                       "ORDER BY kind LIMIT 4", (asset,)).fetchall()
    return row["name"], " / ".join(f"{r[0].upper()} {r[1]}" for r in found) or "주소 미기록"


WORDS = {"flow": "흐름", "auth": "인증", "dhcp": "주소 할당", "firewall": "방화벽", "ids": "침입 탐지", "allow": "허용", "deny": "거절",
         "success": "성공", "failure": "실패", "unanswered": "응답 없음"}


def evidence(rows):
    result = []
    for row in rows:
        parts = [WORDS.get(row["kind"], row["kind"]), WORDS.get(row["action"], row["action"]) if row["action"] != row["kind"] else None, row["actor"], " → ".join(filter(None, (row["src"], row["dst"]))),
                 row["port"] and f"포트 {row['port']}", row["proto"], row["sent"] is not None and f"송신 {row['sent']:,}바이트",
                 row["returned"] is not None and f"수신 {row['returned']:,}바이트"]
        result.append(dict(event=row["id"], at=row["stamp"] // SECOND, file=row["file"], line=row["line"],
                           position=row["position"], text=" ".join(str(p) for p in parts if p)))
    return result


def latest(db, asset):
    return evidence(db.execute("SELECT * FROM net_events WHERE asset_id=? ORDER BY id DESC LIMIT 3", (asset,)).fetchall())


def repeated_failures(events, settings, window):
    """Same sliding window and re-arming as denied_ports, counting failures of one account."""
    span = settings["window_seconds"] * SECOND
    for account, attempts in groupby(events, key=itemgetter(0)):
        window.clear()
        for _, stamp, event_id, failed in attempts:
            while window.front and stamp - window.front[0][0] > span:
                window.popleft()
            below = len(window) < settings["min_failures"]
            if failed:
                window.append((stamp, event_id))
                if below and len(window) >= settings["min_failures"]:
                    yield finding("auth_failures", settings, window.front[0][0], stamp,
                                  {"account": account, "failures": len(window)})


def config(settings):
    spike = dict(bucket_seconds=300, history_buckets=12, min_samples=6, multiplier=settings["spike_multiplier"])
    return dict(
        denied_ports=dict(window_seconds=settings["denied_window_seconds"], min_distinct_ports=settings["denied_ports"]),
        login=dict(window_seconds=settings["auth_window_seconds"], min_failures=settings["auth_failures"],
                   success_within_seconds=min(120, settings["auth_window_seconds"])),
        traffic=dict(spike, min_bytes=settings["spike_minimum_mb"] * 1_000_000),
        denials=dict(spike, min_bytes=settings["denied_minimum"]),
        local=dict(spike, min_bytes=settings["local_spike_minimum_mb"] * 1_000_000),
    )


def seconds(text):
    return int(datetime.fromisoformat(text).timestamp())


def run(rule, rows, settings, window):
    """Yield completed findings with their evidence copied before the live window advances."""
    for item in rule(rows, settings, window):
        if "reason" in item:
            continue  # An insufficient baseline is not evidence of an increase.
        ids = list(window.ids())[item.get("current_offset", 0):]
        item["count"] = len(ids)
        item["ids"] = ids if len(ids) <= KEEP else ids[:KEEP // 2] + ids[-KEEP // 2:]
        yield item


def spike_text(item, unit):
    o, c = item["observed"], item["criteria"]
    return (f"{o['current_bytes']:,}{unit} · 과거 평균 {o['mean_bytes']:,.0f}{unit} (표본 {o['baseline_samples']}개)",
            f"{c['bucket_seconds'] // 60}분 단위, 기록이 있는 직전 {c['min_samples']}개 이상 구간 평균의 {c['multiplier']}배이면서 "
            f"{c['min_bytes']:,}{unit} 이상 · 적용 기준 {o['threshold_bytes']:,}{unit}")


def evaluate(store, source, now=None):
    """Run the existing rules over the stored window around the newly added events of each waiting subject."""
    now = int(now or time.time())
    created = 0
    with store.read() as db:
        settings = store.settings(db)
        waiting = db.execute("SELECT kind,subject,since FROM net_pending WHERE source_id=? ORDER BY since LIMIT 2000",
                             (source["id"],)).fetchall()
    if not waiting:
        return created
    rules = config(settings)
    cooldown = settings["cooldown_minutes"] * 60
    with closing(sqlite3.connect("")) as scratch, store.write() as db:
        window = Window(scratch)

        def report(kind, subject, item, observed, criteria, plain, signature, asset=None):
            nonlocal created
            rows = db.execute(f"SELECT * FROM net_events WHERE id IN ({','.join('?' * len(item['ids']))}) ORDER BY stamp,id",
                              [int(i) for i in item["ids"]]).fetchall()
            asset = asset or next((row["asset_id"] for row in reversed(rows) if row["asset_id"]), None)
            created += raise_alert(db, kind, f"{source['id']}:{subject}", signature, seconds(item["start"]), seconds(item["end"]),
                                   now, observed=observed, criteria=criteria, plain=plain, evidence=evidence(rows),
                                   total=item["count"], asset=asset, source=source["id"], nature=source["nature"],
                                   cooldown=cooldown) is not None

        # Alerts and the removal of their waiting entries commit together. The caller holds the polling lock.
        db.executemany("DELETE FROM net_pending WHERE source_id=? AND kind=? AND subject=?",
                       [(source["id"], row["kind"], row["subject"]) for row in waiting])
        for kind, subject, since in map(tuple, waiting):
            def rows(columns, where, span):
                return ((subject, *row) for row in db.execute(
                    f"SELECT stamp, CAST(id AS TEXT), {columns} FROM net_events WHERE source_id=? AND {where} "
                    "AND stamp>=? ORDER BY stamp, id", (source["id"], subject, since - span * SECOND)))

            def recent(items):
                return (item for item in items if seconds(item["end"]) >= since // SECOND)

            if kind == "auth":
                login = rules["login"]
                where = "actor=? AND kind='auth'"
                span = login["window_seconds"]
                for item in recent(run(repeated_failures, rows("action='failure'", where, span), login, window)):
                    n = item["observed"]["failures"]
                    report("auth_failures", subject, item, f"계정 {subject} · 인증 실패 {n}회",
                           f"{span}초 안에 {login['min_failures']}회 이상 실패", f"한 계정에서 인증 실패 {n}회", item["end"])
                for item in recent(run(login_after_failures, rows("action='failure'", where, span), login, window)):
                    o = item["observed"]
                    text = f"인증 실패 {o['failures']}회, 마지막 실패 {o['seconds_since_last_failure']:g}초 후 성공"
                    report("auth_success", subject, item, f"계정 {subject} · {text}",
                           f"{span}초 안에 {login['min_failures']}회 이상 실패 후 {login['success_within_seconds']}초 이내 성공",
                           text, item["end"])
            elif kind == "deny":
                where, ports = "src=? AND action='deny'", rules["denied_ports"]
                for item in recent(run(denied_ports, rows("port", where + " AND port IS NOT NULL", ports["window_seconds"]),
                                       ports, window)):
                    o = item["observed"]
                    text = f"거절 {o['denials']}건, 서로 다른 포트 {o['distinct_ports']}종"
                    report("deny_increase", subject + ":ports", item, f"{subject} · {text}",
                           f"{ports['window_seconds']}초 안에 서로 다른 거절 포트 {ports['min_distinct_ports']}종 이상", text, item["end"])
                rule = rules["denials"]
                for item in recent(run(outbound_spike, rows("1", where, rule["bucket_seconds"] * (rule["history_buckets"] + 1)),
                                       rule, window)):
                    observed, criteria = spike_text(item, "건")
                    report("deny_increase", subject + ":volume", item, f"{subject} · 거절 {observed}", criteria, "거절 " + observed,
                           bucket(item))
            else:
                rule = rules["traffic"]
                for column, label in (("sent", "송신량"), ("returned", "수신량")):
                    for item in recent(run(outbound_spike, rows(column, f"asset_id=? AND {column} IS NOT NULL",
                                                                rule["bucket_seconds"] * (rule["history_buckets"] + 1)), rule, window)):
                        observed, criteria = spike_text(item, "바이트")
                        name, _ = describe(db, subject)
                        report("traffic_increase", f"{subject}:{column}", item, f"{name} · {label} {observed}", criteria,
                               f"관측 장비의 {label} {observed}", bucket(item), subject)
    return created


def bucket(item):
    width = item["criteria"]["bucket_seconds"]
    return "bucket:" + str(seconds(item["observed"]["current_first_at"]) // width)


def local_traffic(store, now=None):
    """The same baseline rule over this PC's own completed minutes."""
    now = int(now or time.time())
    with closing(sqlite3.connect("")) as scratch, store.write() as db:
        settings = store.settings(db)
        rule = config(settings)["local"]
        start = now - rule["bucket_seconds"] * (rule["history_buckets"] + 1)
        window = Window(scratch)
        for column, label in (("tx", "송신량"), ("rx", "수신량")):
            rows = (("local", row[0] * SECOND, str(row[0]), row[1]) for row in db.execute(
                f"SELECT minute, sum({column}) FROM net_traffic WHERE main=1 AND minute>=? GROUP BY minute ORDER BY minute", (start,)))
            for item in run(outbound_spike, rows, rule, window):
                if seconds(item["end"]) < now - 180:
                    continue
                observed, criteria = spike_text(item, "바이트")
                raise_alert(db, "traffic_increase", "local:" + column, bucket(item), seconds(item["observed"]["current_first_at"]),
                            seconds(item["end"]), now, observed=f"이 PC · {label} {observed}", criteria=criteria,
                            plain=f"이 PC의 {label} {observed}", total=item["count"],
                            evidence=[dict(at=int(i), text="이 PC의 1분 단위 인터페이스 카운터") for i in item["ids"]],
                            cooldown=settings["cooldown_minutes"] * 60)


def check_state(store, now=None, *, since=0):
    """Silence and long absence. Neither one proves that a device or service is down.

    `since` is when this process began watching. Time while the program was closed is not silence.
    """
    now = int(now or time.time())
    with store.write() as db:
        settings = store.settings(db)
        sources = db.execute("SELECT * FROM net_sources WHERE state='running'").fetchall()
        for source in sources:
            base = max(source["last_data_at"] or 0, source["started_at"] or source["created_at"], since)
            limit = source["silent_minutes"] * 60
            if now - base >= limit:
                last = f"마지막 새 기록 {clock(source['last_data_at'])}" if source["last_data_at"] else "수집 시작 후 새 기록 없음"
                extra = f" · {source['error']}" if source["error"] else ""
                raise_alert(db, "collection_stopped", source["id"], str(base), base + limit, now, now,
                            observed=f"{source['name']} · {last}{extra}", criteria=f"{source['silent_minutes']}분 이상 새 기록 없음",
                            plain=f"한 로그 출처에서 {(now - base) // 60}분 동안 새 기록 없음", source=source["id"],
                            nature=source["nature"], evidence=[dict(at=source["last_data_at"] or base, text=last)], cooldown=0)
        horizon = settings["unseen_hours"] * 3600
        active = {row["name"] for row in sources if (row["last_data_at"] or 0) > now - horizon}
        if not active:
            return
        # Only assets that a still-active source used to report can be called unobserved.
        rows = db.execute(f"""SELECT a.id, a.name, a.last_seen, s.nature FROM net_assets a JOIN net_asset_sources s ON s.asset_id=a.id
                              WHERE a.managed=1 AND a.last_seen<? AND s.source IN ({','.join('?' * len(active))})
                              GROUP BY a.id ORDER BY a.last_seen LIMIT 200""", (now - horizon, *active)).fetchall()
        for row in rows:
            raise_alert(db, "asset_unseen", row["id"], str(row["last_seen"]), row["last_seen"] + horizon, now, now,
                        observed=f"{row['name']} · 마지막 관측 {clock(row['last_seen'])}",
                        criteria=f"수집 중인 출처에서 {settings['unseen_hours']}시간 이상 관측되지 않음",
                        plain=f"관리 자산이 {(now - row['last_seen']) // 3600}시간 동안 관측되지 않음",
                        reason="오프라인으로 판정하지 않았습니다.", asset=row["id"], nature=row["nature"], cooldown=0,
                        evidence=[dict(at=row["last_seen"], text="마지막 관측 시각")])


def view(row):
    title, advice = TYPES[row["type"]]
    keys = ("id", "type", "asset_id", "source_id", "nature", "first_at", "last_at", "count", "status", "note")
    return dict({key: row[key] for key in keys}, title=title, advice=advice, **json.loads(row["detail"]))


def listing(db, status="all", kind=None, asset=None, page=1, size=30, *, alert_id=None):
    where, args = ["1"], []
    for column, value in (("status", None if status == "all" else status), ("type", kind), ("asset_id", asset), ("id",alert_id)):
        if value:
            where.append(f"a.{column}=?")
            args.append(value)
    clause = " AND ".join(where)
    total = db.execute("SELECT count(*) FROM net_alerts a WHERE " + clause, args).fetchone()[0]
    rows = db.execute("""SELECT a.*, s.name AS source_name, n.name AS asset_name, n.trusted FROM net_alerts a
                         LEFT JOIN net_sources s ON s.id=a.source_id LEFT JOIN net_assets n ON n.id=a.asset_id
                         WHERE """ + clause + " ORDER BY a.status<>'open', a.last_at DESC, a.id LIMIT ? OFFSET ?",
                      [*args, size, (page - 1) * size]).fetchall()
    items = [dict(view(row), source=row["source_name"], asset=row["asset_name"], trusted=bool(row["trusted"])) for row in rows]
    opened = db.execute("SELECT count(*) FROM net_alerts WHERE status='open'").fetchone()[0]
    return dict(items=items, total=total, page=page, size=size, open=opened,
                types={key: title for key, (title, _) in TYPES.items()})
