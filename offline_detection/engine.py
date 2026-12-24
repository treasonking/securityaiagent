"""Ordered, evidence-linked rules for synthetic firewall and login observations."""

import json
import sqlite3
from collections import Counter, deque
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from itertools import groupby, islice
from operator import itemgetter

from .records import EPOCH, SECOND, denials, index_events, logins, read_config, sends
from .window import PAGE, Window


def iso(micros: int) -> str:
    time = EPOCH + timedelta(microseconds=micros)
    return time.isoformat(timespec="microseconds").replace("+00:00", "Z")


def finding(rule, criteria, start, end, observed):
    # IDs are copied from the live window before the rule advances.
    return {
        "rule_id": rule,
        "start": iso(start),
        "end": iso(end),
        "observed": observed,
        "criteria": criteria,
    }


def denied_ports(events, settings: dict, window: Window):
    minimum = settings["min_distinct_ports"]
    span = settings["window_seconds"] * SECOND
    for source, group in groupby(events, key=itemgetter(0)):
        window.clear()
        counts = Counter()
        for _, stamp, event_id, port in group:
            while window.front and stamp - window.front[0][0] > span:
                old_port = window.popleft()[2]
                counts[old_port] -= 1
                if counts[old_port] == 0:
                    del counts[old_port]
            # Re-arm only after older ports expire below the threshold.
            was_below = len(counts) < minimum
            window.append((stamp, event_id, port))
            counts[port] += 1
            if was_below and len(counts) >= minimum:
                yield finding("denied_ports", settings, window.front[0][0], stamp, {
                    "src_ip": source,
                    "ports": sorted(counts),
                    "distinct_ports": len(counts),
                    "denials": len(window),
                })


def login_after_failures(events, settings: dict, window: Window):
    span = settings["window_seconds"] * SECOND
    max_delay = settings["success_within_seconds"] * SECOND
    for account, attempts in groupby(events, key=itemgetter(0)):
        window.clear()
        last_failure = None
        for _, stamp, event_id, failed in attempts:
            while window.front and stamp - window.front[0][0] > span:
                window.popleft()
            if failed:
                window.append((stamp, event_id))
                last_failure = stamp
                continue
            count = len(window)
            if count >= settings["min_failures"] and stamp - last_failure <= max_delay:
                window.append((stamp, event_id))
                yield finding("login_after_failures", settings, window.front[0][0], stamp, {
                    "account": account,
                    "failures": count,
                    "seconds_since_last_failure": (stamp - last_failure) / SECOND,
                    "success_id": event_id,
                })
            window.clear()


def outbound_spike(events, settings: dict, window: Window):
    """Only populated, preceding UTC buckets contribute to the baseline."""
    width = settings["bucket_seconds"] * SECOND
    multiplier = Fraction(str(settings["multiplier"]))
    for device, device_flows in groupby(events, key=itemgetter(0)):
        window.clear()
        history = deque()
        historical_bytes = 0
        for number, group in groupby(device_flows, key=lambda row: row[1] // width):
            while history and number - history[0][0] > settings["history_buckets"]:
                _, expired_bytes, rows = history.popleft()
                historical_bytes -= expired_bytes
                for _ in range(rows):
                    window.popleft()

            prior_count = len(window)
            _, first, event_id, total = next(group)
            window.append((first, event_id))
            last = first
            for _, last, event_id, size in group:
                window.append((last, event_id))
                total += size

            count = len(history)
            threshold = None
            if count >= settings["min_samples"]:
                # Exact ceil of a rational product; no float rounding at the boundary.
                divisor = multiplier.denominator * count
                scaled = historical_bytes * multiplier.numerator
                threshold = max(settings["min_bytes"], (scaled + divisor - 1) // divisor)
            if threshold is None or total >= threshold:
                result = finding("outbound_spike", settings, window.front[0][0], last, {
                    "device": device,
                    "current_first_at": iso(first),
                    "current_last_at": iso(last),
                    "current_bytes": total,
                    "baseline_samples": count,
                    "baseline_bytes": [size for _, size, _ in history],
                    "mean_bytes": historical_bytes / count if threshold is not None else None,
                    "threshold_bytes": threshold,
                })
                if threshold is None:
                    result["reason"] = "판정 보류 · 기준선 표본 부족"
                # Current IDs form an exact suffix of the full evidence sequence.
                result["current_offset"] = prior_count
                yield result

            history.append((number, total, len(window) - prior_count))
            historical_bytes += total


@dataclass
class Report:
    db: sqlite3.Connection
    summary: dict

    def _ids(self, finding_id: int, offset: int = 0) -> Iterator[str]:
        pages = self.db.execute("""SELECT ids FROM evidence WHERE finding = ? AND page >= ?
                                   ORDER BY page""", (finding_id, offset // PAGE))
        for (data,) in pages:
            yield from islice(json.loads(data), offset % PAGE, None)
            offset = 0

    def rows(self, section: str, *, stream_ids: bool = False) -> Iterator[dict]:
        if section == "errors":
            for line, reason in self.db.execute("SELECT line, reason FROM errors ORDER BY line"):
                yield {"line": line, "reason": reason}
            return
        rows = self.db.execute("""SELECT rowid, body FROM findings WHERE section = ?
                                  ORDER BY end_time, rule, first_id""", (section,))
        for rowid, body in rows:
            item = json.loads(body)
            offset = item.pop("current_offset", None)
            if "event_ids" not in item:
                ids = self._ids(rowid)
                item["event_ids"] = ids if stream_ids else list(ids)
            if offset is not None:
                ids = item["event_ids"]
                item["observed"]["current_event_ids"] = (
                    ids[offset:] if isinstance(ids, list) else self._ids(rowid, offset)
                )
            yield item


def store_finding(db: sqlite3.Connection, section: str, item: dict, window: Window):
    # Sort only the metadata of very large findings. Save evidence while the
    # rule is suspended so later expiration never changes the reported IDs.
    if len(window) <= PAGE:
        item["event_ids"] = list(window.ids())
    inserted = db.execute("INSERT INTO findings VALUES (?, ?, ?, ?, ?)",
                          (section, item["end"], item["rule_id"], window.front[0][1],
                           json.dumps(item, ensure_ascii=False)))
    if "event_ids" not in item:
        ids = window.ids()
        for page in range((len(window) + PAGE - 1) // PAGE):
            data = json.dumps(list(islice(ids, PAGE)), ensure_ascii=False)
            db.execute("INSERT INTO evidence VALUES (?, ?, ?)", (inserted.lastrowid, page, data))


@contextmanager
def open_report(source, config_path) -> Iterator[Report]:
    """Use a private, automatically deleted database for sorting and report rows."""
    config = read_config(config_path)
    with closing(sqlite3.connect("")) as db:
        db.execute("PRAGMA temp_store=FILE")
        # The pager and the external sorter both consume memory during the
        # uniqueness check. A 1 MiB cache keeps those concurrent buffers small.
        db.execute("PRAGMA cache_size=-1024")
        index_events(source, db)
        accepted = db.execute("SELECT count(*) FROM events").fetchone()[0]
        excluded = db.execute("SELECT count(*) FROM errors").fetchone()[0]
        db.execute("CREATE TABLE findings (section TEXT, end_time TEXT, rule TEXT, first_id TEXT, body TEXT)")
        db.execute("""CREATE TABLE evidence (finding INTEGER, page INTEGER, ids TEXT,
                      PRIMARY KEY (finding, page)) WITHOUT ROWID""")
        window = Window(db)

        def results():
            # Open one SQLite sorter at a time.
            yield from denied_ports(denials(db), config["denied_ports"], window)
            yield from login_after_failures(logins(db), config["login_after_failures"], window)
            yield from outbound_spike(sends(db), config["outbound_spike"], window)

        counts = Counter()
        deferred = 0
        for item in results():
            rule = item["rule_id"]
            if "reason" in item:
                section = "deferred"
                deferred += 1
            else:
                section = "alerts"
                counts[rule] += 1
            store_finding(db, section, item, window)
        window.clear()
        db.commit()
        yield Report(db, {
            "total_lines": accepted + excluded,
            "accepted": accepted,
            "excluded": excluded,
            "alerts": sum(counts.values()),
            "alerts_by_rule": {rule: counts[rule] for rule in sorted(config)},
            "deferred": deferred,
        })


def analyze(source, config_path) -> dict:
    """Preserve the dictionary API for callers that need the complete report."""
    with open_report(source, config_path) as report:
        return {
            "summary": report.summary,
            "alerts": list(report.rows("alerts")),
            "deferred": list(report.rows("deferred")),
            "errors": list(report.rows("errors")),
        }
