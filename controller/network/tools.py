"""Seven argument-free reads for the existing orchestrator. Summaries are safe to send; refs stay local."""
from datetime import datetime
import re
import time
from typing import Literal, get_args

from controller.network import alerts, assets, views

Tool = Literal["get_local_network_summary", "list_managed_assets", "get_asset_observations", "get_traffic_summary",
               "list_monitoring_alerts", "get_monitor_health", "compare_observation_periods"]
NAMES = get_args(Tool)
KINDS = {"securitylab": "보안 실습 로그", "winfw": "방화벽 로그", "auth": "인증 로그", "zeek": "연결 로그",
         "suricata": "침입 탐지 로그", "dhcp": "주소 할당 로그"}
# Fixed order in which an operator should look. It is a review order, not a severity score.
FIRST = ("data_gap", "collection_stopped", "auth_success", "identity_change", "deny_increase", "auth_failures", "new_asset",
         "traffic_increase", "asset_unseen")


def ref(area, label, key=None):
    return dict(area=area, label=label, id=key)


class Reader:
    """`selected` is an alert chosen in the UI, never by the model."""

    def __init__(self, network, selected=None):
        self.store, self.monitor, self.selected = network.store, network.monitor, selected

    def read(self, name):
        with self.store.read() as db:
            return getattr(self, name)(db, int(time.time()))

    def identifiers(self):
        """Names the operator may type into a question, to be masked before any external request."""
        with self.store.read() as db:
            rows = db.execute("""SELECT name FROM net_assets UNION SELECT value FROM net_identities WHERE kind='host'
                                 UNION SELECT name FROM net_sources
                                 UNION SELECT title FROM net_cases
                                 UNION SELECT description FROM net_cases
                                 UNION SELECT note FROM net_cases
                                 UNION SELECT note FROM net_assets
                                 UNION SELECT note FROM net_alerts
                                 UNION SELECT DISTINCT subject FROM net_alerts WHERE type LIKE 'auth%'""")
            names = {row[0].partition(":")[2] if row[0].startswith("src_") else row[0] for row in rows}
        return [name for name in names if len(name) >= 2]

    def nature(self, db):
        rows = {row[0] for row in db.execute("SELECT DISTINCT nature FROM net_sources")}
        return "합성 자료 포함" if "synthetic" in rows else "실제 자료로 등록된 출처"

    def get_local_network_summary(self, db, now):
        data = self.monitor.traffic.snapshot()
        rows = data["interfaces"]
        up = [row for row in rows if row["status"] == "up"]
        if data["error"] or not data["updated_at"]:
            return 0, "이 PC의 네트워크 정보를 읽지 못했습니다.", False, []
        main = [row for row in up if row["main"]]
        rate = [(row["rx_rate"], row["tx_rate"]) for row in main if row["rx_rate"] is not None]
        speed = ("현재 초당 수신 " + views.size_text(sum(r[0] for r in rate)) + ", 송신 " + views.size_text(sum(r[1] for r in rate))
                 if rate else "현재 속도 측정 전")
        faults = [sum(row[key] or 0 for row in up) for key in ("rx_errors", "tx_errors", "rx_drops", "tx_drops")]
        return (len(rows), f"이 PC의 인터페이스 {len(rows)}개 중 {len(up)}개 연결 · 기본 게이트웨이 "
                f"{'설정됨' if main else '확인되지 않음'} · {speed} · 부팅 후 누적 오류 {faults[0] + faults[1]}건, 드롭 {faults[2] + faults[3]}건",
                True, [ref("overview", f"{row['name']} · {', '.join(row['ipv4']) or 'IPv4 없음'}") for row in up[:6]])

    def list_managed_assets(self, db, now):
        c = assets.counts(db)
        fresh = db.execute("""SELECT n.id, a.name, n.asset_id FROM net_alerts n LEFT JOIN net_assets a ON a.id=n.asset_id
                              WHERE n.type='new_asset' AND n.status='open' ORDER BY n.last_at DESC""").fetchall()
        return (c["total"], f"자산 목록 {c['total']}대 · 관리 자산 {c['managed']}대 · 미확인 장비 {c['unmanaged']}대 · 신뢰 등록 {c['trusted']}대 · "
                f"검토하지 않은 신규 관측 {len(fresh)}건 · 신규 관측은 악성 판정이 아님", bool(c["total"]),
                [ref("alerts", f"신규 관측 · {row[1] or '여러 장비'}", row[0]) for row in fresh[:8]])

    def get_asset_observations(self, db, now):
        hour, day = (db.execute("SELECT count(DISTINCT asset_id), count(*) FROM net_events WHERE stamp>=? AND asset_id IS NOT NULL",
                                ((now - length) * 1_000_000,)).fetchone() for length in (3600, 86400))
        never = assets.counts(db)["never_observed"]
        rows = db.execute("SELECT id,name FROM net_assets WHERE last_seen>=? ORDER BY last_seen DESC LIMIT 8", (now - 86400,)).fetchall()
        return (day[1], f"관측 장비 최근 1시간 {hour[0]}대, 최근 24시간 {day[0]}대 · 장비와 연결된 기록 24시간 {day[1]:,}건 · "
                f"목록에만 있고 관측 기록이 없는 자산 {never}대 · 미관측은 오프라인 판정이 아님 · {self.nature(db)}", bool(day[1]),
                [ref("assets", row[1], row[0]) for row in rows])

    def get_traffic_summary(self, db, now):
        t = views.window_totals(db, now - 3600, now)
        local = (f"이 PC 최근 1시간 중 {t['minutes']}분 측정 · 수신 {views.size_text(t['rx'])}, 송신 {views.size_text(t['tx'])}"
                 if t["minutes"] else "이 PC의 분 단위 측정 자료 없음")
        seen = (f"관측 로그 최근 1시간 {t['events']:,}건, 거절 {t['denied']:,}건"
                + (f", 기록된 송신량 {views.size_text(t['sent'])}" if t["measured"] else ", 송신량이 있는 기록 없음")
                + " · " + self.nature(db) if t["events"] else "관측 로그 최근 1시간 기록 없음")
        return t["minutes"] + t["events"], local + " / " + seen, bool(t["minutes"] or t["events"]), [ref("traffic", "최근 1시간 그래프", "1h")]

    def list_monitoring_alerts(self, db, now):
        if self.selected:
            row = db.execute("SELECT * FROM net_alerts WHERE id=?", (self.selected,)).fetchone()
            if not row:
                return 0, "선택한 경보를 찾을 수 없습니다.", False, []
            item = alerts.view(row)
            return (item["count"], f"선택 경보 {item['title']} · {'합성' if item['nature'] == 'synthetic' else '실제'} 자료 · 관측 {item['plain']} · "
                    f"판단 기준 {item['criteria']} · 반복 {item['count']}회 · 근거 {item['evidence_count']}건 · "
                    f"{item['reason'] or '원인은 확인하지 않음'} · 권장 {item['advice']}", True,
                    [ref("alerts", f"{item['title']} · {item['observed']}", item["id"])])
        since = int(datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        found = views.alert_counts(db, since)
        opened = db.execute("SELECT type, count(*) FROM net_alerts WHERE status='open' GROUP BY type").fetchall()
        watching = db.execute("SELECT count(*) FROM net_sources WHERE state='running'").fetchone()[0]
        order = sorted((row[0] for row in opened), key=FIRST.index)
        rows = db.execute("SELECT * FROM net_alerts WHERE last_at>=? OR status='open' ORDER BY status<>'open', last_at DESC LIMIT 8", (since,)).fetchall()
        total = sum(n for _, n in found)
        text = f"오늘 모니터링 경보 {total}건" + (" · " + ", ".join(f"{name} {n}건" for name, n in found) if found else "")
        text += f" · 전체 미검토 {sum(r[1] for r in opened)}건"
        if order:
            text += " · 우선 검토 순서 " + " → ".join(alerts.TYPES[key][0] for key in order[:4]) + f" · 첫 항목 권장 {alerts.TYPES[order[0]][1]}"
        text += f" · 수집 중인 로그 출처 {watching}개" + ("" if watching else ", 로그 기반 경보는 확인할 수 없음")
        items = [alerts.view(row) for row in rows]
        return total, text, bool(watching or items), [ref("alerts", f"{i['title']} · {i['observed']}", i["id"]) for i in items]

    def get_monitor_health(self, db, now):
        rows = views.sources(db, self.monitor, now)
        states = {key: sum(r["state"] == key for r in rows) for key in ("running", "paused", "stopped")}
        bad = [r for r in rows if r["state"] == "running" and (r["silent"] or r["error"])]
        if not rows:
            return 0, "등록한 로그 출처가 없습니다. 이 PC의 인터페이스만 측정하고 있습니다.", False, [ref("settings", "모니터링 설정")]
        lost = db.execute("SELECT count(*) FROM net_alerts WHERE type='data_gap' AND status='open'").fetchone()[0]
        text = (f"로그 출처 {len(rows)}개 · 수집 중 {states['running']}개, 일시정지 {states['paused']}개, 종료 {states['stopped']}개 · 새 기록이 없거나 읽지 못한 출처 {len(bad)}개"
                + (" (" + ", ".join(KINDS[r["kind"]] for r in bad[:4]) + ")" if bad else "")
                + f" · 제외한 행 {sum(r['excluded'] for r in rows):,}건 · 검토하지 않은 자료 누락 {lost}건 · 수집기 {'동작 중' if self.monitor.alive else '중지됨'}"
                + (f" · 저장 또는 수집 오류가 {self.monitor.failures:,}회 연속 발생 중" if self.monitor.failures else ""))
        return len(rows), text, True, [ref("settings", f"{r['name']} · {r['error'] or '새 기록 없음'}", r["id"]) for r in bad[:8]] or [ref("settings", "모니터링 설정")]

    def compare_observation_periods(self, db, now):
        current, before = views.window_totals(db, now - 3600, now), views.window_totals(db, now - 25 * 3600, now - 3600)
        parts = []
        if current["minutes"] >= 5 and before["minutes"] >= 60:
            for key, label in (("tx", "송신"), ("rx", "수신")):
                a, b = current[key] / current["minutes"], before[key] / before["minutes"]
                parts.append(f"이 PC 분당 {label} {views.size_text(a)}, 직전 24시간 평균 {views.size_text(b)}" + (f", {a / b:.1f}배" if b else ""))
        else:
            parts.append(f"이 PC의 비교 표본 부족 (최근 {current['minutes']}분, 기준 {before['minutes']}분)")
        enough = len(parts) > 1
        hours = db.execute("SELECT count(DISTINCT stamp/3600000000) FROM net_events WHERE stamp>=? AND stamp<?",
                           ((now - 25 * 3600) * 1_000_000, (now - 3600) * 1_000_000)).fetchone()[0]
        if hours >= 3:
            for key, label in (("events", "관측 기록"), ("denied", "거절 기록")):
                parts.append(f"{label} 최근 1시간 {current[key]:,}건, 기록이 있는 시간 평균 {before[key] / hours:,.1f}건")
            if current["measured"] and before["measured"]:
                parts.append(f"관측 장비 송신량 최근 1시간 {views.size_text(current['sent'])}, 기록이 있는 시간 평균 {views.size_text(before['sent'] / hours)}")
            parts.append(self.nature(db))
            enough = True
        else:
            parts.append(f"관측 로그의 비교 표본 부족 (기준 {hours}시간)")
        return current["minutes"] + current["events"], " · ".join(parts), enough, [ref("traffic", "최근 24시간 그래프", "24h")]


def focus(selection, text):
    """An alert opened in the UI stays the subject, unless the question is plainly about something wider."""
    if selection.monitoring and re.search("오늘|전체|최근|모든|우선|평소|수집|모니터링|네트워크|목록", text) \
            and not re.search(r"(이|선택한|해당)\s*경보", text):
        return selection.model_copy(update={"monitoring": None})
    return selection


def plan(text, selected=False):
    """Offline routing for monitoring questions. Empty when the question is about something else."""
    picks = []
    mine = re.search(r"내\s*PC|이\s*PC|내\s*컴퓨터|로컬\s*네트워크|인터페이스|게이트웨이", text, re.I)
    state = re.search(r"네트워크\s*(의\s*)?상태", text)
    changed = re.search("변했|변한|변화|달라", text)
    if mine or state:
        picks.append("get_local_network_summary")
    if state and not mine or re.search(r"한\s*시간|1\s*시간|트래픽|송수신", text):
        picks.append("get_traffic_summary")
    if changed or re.search(r"평소|(송신|수신|전송)량|직전.*기간|기간.*비교", text):
        picks.append("compare_observation_periods")
    if re.search(r"관리\s*목록|자산|신규\s*장비|새로.*(장비|관측)|장비.*관측|미확인\s*장비", text):
        picks.extend(["list_managed_assets", "get_asset_observations"])
    if (state and not mine or changed or re.search(r"오늘.*경보|모니터링\s*경보|우선\s*확인.*항목|방어\s*관점|증가.*장비", text)
            or selected and re.search("경보|이유|왜|설명", text)):
        picks.append("list_monitoring_alerts")
    if state and not mine or re.search(r"수집|모니터링.{0,12}(상태|설정|동작|정상|중단)|방어\s*관점", text):
        picks.append("get_monitor_health")
    return list(dict.fromkeys(picks))
