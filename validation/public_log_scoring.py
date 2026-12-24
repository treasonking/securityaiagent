"""Reference the published default contracts without importing the detector."""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import chain

PORT, LOGIN, VOLUME = "denied_ports", "login_after_failures", "outbound_spike"


def predictions(sample, report):
    if report["errors"] or report["summary"]["accepted"] != len(sample.events):
        raise ValueError("정규화 입력이 누락되었습니다")
    actual = {}
    for section in ("alerts", "deferred"):
        for item in report[section]:
            key = item["rule_id"], item["event_ids"][-1]
            if key in actual:
                raise ValueError("중복 판정")
            actual[key] = "held" if section == "deferred" else "alert", item
    return actual


def check(actual, rule, events, state, current=None):
    """Match a CLI trigger and its ordered evidence, including the baseline."""
    observed, item = actual.pop((rule, events[-1]["id"]), ("quiet", None))
    if state != observed:
        raise ValueError(f"{rule} 독립 계산 {state} / CLI {observed}")
    if item is not None:
        if item["event_ids"] != [e["id"] for e in events]:
            raise ValueError(f"{rule} 근거 불일치")
        if current is not None:
            values = item["observed"]
            if values["current_event_ids"] != [e["id"] for e in current]:
                raise ValueError("현재 송신량 근거 불일치")
            if values["current_bytes"] != sum(e["bytes_sent"] for e in current):
                raise ValueError("현재 송신량 합계 불일치")
    return observed


def finish(actual):
    if actual:
        raise ValueError("대조되지 않은 추가 판정")


def score_login(sample, report):
    actual = predictions(sample, report)
    counts = Counter(tp=0, fn=0, unknown_alert=0, unknown_quiet=0)
    failures = defaultdict(list)
    for row in sorted(sample.events, key=lambda r: (r["time"], r["result"] == "failure", r["id"])):
        account = row["account"]
        if row["result"] == "failure":
            failures[account].append(row)
            continue
        now = datetime.fromisoformat(row["time"])
        prior = [e for e in failures.pop(account, [])
                 if (now - datetime.fromisoformat(e["time"])).total_seconds() <= 60]
        if not prior:
            reason = "no_failure"
        elif len(prior) < 3:
            reason = "one_or_two"
        elif (now - datetime.fromisoformat(prior[-1]["time"])).total_seconds() > 10:
            reason = "late"
        else:
            reason = None
        state = check(actual, LOGIN, prior + [row], "quiet" if reason else "alert")
        label = sample.labels.get(row["id"])
        if label == "positive":
            counts["tp" if state == "alert" else "fn"] += 1
            if reason:
                counts["fn_" + reason] += 1
        elif label == "unknown":
            counts["unknown_" + state] += 1
        else:
            counts["warmup_" + state] += 1
    finish(actual)
    return {"coverage": dict(sample.counts), "success_events": {**counts, "fp": None, "tn": None}}


def score_network(sample, report):
    actual = predictions(sample, report)
    hosts = defaultdict(list)
    buckets = defaultdict(list)
    for row in sorted(sample.events, key=lambda r: (r["time"], r["id"])):
        if row["action"] == "deny":
            hosts[row["src_ip"]].append(row)
        else:
            minute = int(datetime.fromisoformat(row["time"]).timestamp()) // 60
            buckets[row["device"], minute].append(row)

    # Recompute each window from raw rows, without the production rolling counter.
    ports = Counter(alerts=0, max_distinct_30s=0)
    for rows in hosts.values():
        times = [datetime.fromisoformat(r["time"]) for r in rows]
        for i, now in enumerate(times):
            start = bisect_left(times, now - timedelta(seconds=30))
            prior = {r["dst_port"] for r in rows[start:i]}
            distinct = len(prior | {rows[i]["dst_port"]})
            ports["max_distinct_30s"] = max(ports["max_distinct_30s"], distinct)
            fires = len(prior) < 3 <= distinct
            state = check(actual, PORT, rows[start:i + 1], "alert" if fires else "quiet")
            ports["alerts"] += state == "alert"

    volume = Counter(tp=0, fp=0, fn=0, tn=0, buckets=len(buckets))
    decisions = {}
    for (device, minute), current in buckets.items():
        history = [buckets[device, t] for t in range(minute - 4, minute) if (device, t) in buckets]
        previous = list(chain.from_iterable(history))
        past = sum(e["bytes_sent"] for e in previous)
        total = sum(e["bytes_sent"] for e in current)
        if len(history) < 3:
            expected = "held"
        elif total >= 100 and total * len(history) >= 3 * past:
            expected = "alert"
        else:
            expected = "quiet"
        state = check(actual, VOLUME, previous + current, expected, current)
        decisions[device, minute] = expected
        labels = {sample.labels[r["id"]] for r in current}
        if labels == {"Malicious"}:
            key = {"held": "held_positive", "alert": "tp", "quiet": "fn"}[state]
            if key == "fn":
                volume["fn_below_floor" if total < 100 else "fn_below_ratio"] += 1
        elif labels == {"Benign"}:
            key = {"held": "held_negative", "alert": "fp", "quiet": "tn"}[state]
        else:
            key = "unscored_" + state
        volume[key] += 1
    finish(actual)
    return {"coverage": dict(sample.counts), "ports": dict(ports), "volume": dict(volume)}, decisions


def port_case(name, alerts):
    # The malware captures do not have a capture-level port-scan label.
    if name.startswith("malicious-portscan-"):
        return "tp" if alerts else "fn"
    if name == "benign-user-traffic-1":
        return "fp" if alerts else "tn"
    return "unscored_alert" if alerts else "unscored_quiet"
