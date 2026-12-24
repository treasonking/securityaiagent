"""Black-box, labeled scenarios. No sample file or detector code supplies the labels."""

import json
import random
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PORTS = "denied_ports"
AUTH = "login_after_failures"
VOLUME = "outbound_spike"
REPEATS = 20
START = datetime(2024, 2, 29, 23, 59, tzinfo=UTC)
ZONES = [timezone(timedelta(minutes=m)) for m in (330, -210, 0, 765)]


def scenarios():
    # Each case has one scored decision. Tuple entries give the expected evidence
    # positions. An empty tuple is negative, None requires an explicit hold.
    events, labels = [], {}
    rng = random.Random(65817)

    def add(rule, name, rows, expected):
        key = f"{trial}-{name}"
        labels[key] = (rule, expected, len(rows) - 1)
        for pos, (seconds, fields) in enumerate(rows):
            stamp = origin + timedelta(seconds=seconds)
            events.append(dict(id=f"{key}/{pos}", time=stamp.astimezone(rng.choice(ZONES)).isoformat(),
                               **fields))

    for trial in range(REPEATS):
        origin = START + timedelta(hours=trial)
        ports = rng.sample(range(1024, 65536), 3)
        for index, (name, end, pattern, expected) in enumerate([
            ("ports-inside", 29.999999, "abc", (0, 1, 2)),
            ("ports-at", 30, "abc", (0, 1, 2)),
            ("ports-outside", 30.000001, "abc", ()),
            ("ports-repeat", 15, "aba", ()),
            ("ports-duplicate-port", 16, "abbc", (0, 1, 2, 3)),
            ("ports-two-sources", 25, "abC", ()),
            ("ports-same-time", 0, "abc", (0, 1, 2)),
            ("ports-denials-only", 12, "ab+", ()),
        ]):
            address = f"2001:db8:{trial:x}:{index:x}::9"
            rows = []
            for i, symbol in enumerate(pattern):
                moment = end if i == len(pattern) - 1 else min(i * 4, end)
                ip = address.replace("::9", "::a") if symbol == "C" else address
                if i == 1:
                    ip = ip.replace("::9", ":0:0:0:9")
                port = ports["abc".index(symbol.lower())] if symbol != "+" else ports[2]
                rows.append((moment, dict(type="firewall", src_ip=ip, dst_port=port,
                                          device=f"edge-{trial}", bytes_sent=0,
                                          action="allow" if symbol == "+" else "deny")))
            add(PORTS, name, rows, expected)

        for name, times, results, expected in [
            ("auth-inside", (0, 28, 55, 59.999999), "fffs", (0, 1, 2, 3)),
            ("auth-at", (0, 28, 55, 60), "fffs", (0, 1, 2, 3)),
            ("auth-outside", (0, 28, 55, 60.000001), "fffs", ()),
            ("gap-inside", (0, 5, 22, 31.999999), "fffs", (0, 1, 2, 3)),
            ("gap-at", (0, 5, 22, 32), "fffs", (0, 1, 2, 3)),
            ("gap-outside", (0, 5, 22, 32.000001), "fffs", ()),
            ("auth-tie", (0, 1, 6, 6), "fffs", ()),
            ("auth-reset", (0, 1, 5, 6, 7), "ffsfs", ()),
            ("auth-mixed", (0, 1, 5, 6), "fFfs", ()),
            ("auth-success-once", (0, 2, 5, 6, 7), "fffss", (0, 1, 2, 3)),
        ]:
            rows = [(sec, dict(type="auth", account=f"{trial}-{name}-{'other' if state == 'F' else 'owner'}",
                               result="success" if state == "s" else "failure"))
                    for sec, state in zip(times, results, strict=True)]
            add(AUTH, name, rows, expected)

        unit = rng.randrange(60, 161)
        # The first three populated minutes total 3 * unit. A fourth at that
        # volume is exactly 3x the preceding mean, even when split across flows.
        for name, seconds, sizes, expected in [
            ("byte-below", (7, 69, 160, 207), (unit, unit, unit, 3 * unit - 1), ()),
            ("byte-equal", (7, 69, 160, 207), (unit, unit, unit, 3 * unit), (0, 1, 2, 3)),
            ("byte-above", (7, 69, 160, 207), (unit, unit, unit, 3 * unit + 1), (0, 1, 2, 3)),
            ("bucket-before", (0, 60, 120, 179.999999), (90, 70, 60, 220), None),
            ("bucket-start", (0, 60, 120, 180), (90, 70, 60, 220), (0, 1, 2, 3)),
            ("bucket-after", (0, 60, 120, 180.000001), (90, 70, 60, 220), (0, 1, 2, 3)),
            ("history-inside", (0, 120, 180, 299.999999), (90, 70, 60, 220), (0, 1, 2, 3)),
            ("history-expired", (0, 120, 180, 300), (90, 70, 60, 220), None),
            ("history-after", (0, 120, 180, 300.000001), (90, 70, 60, 220), None),
            ("volume-zero", (0, 60, 120, 180), (0, 0, 0, 99), ()),
            ("volume-split", (1, 61, 121, 181, 239), (100, 75, 75, 125, 125), (0, 1, 2, 3, 4)),
            ("volume-split-next", (1, 61, 121, 181, 240), (100, 75, 75, 125, 125), ()),
        ]:
            rows = [(sec, dict(type="firewall", src_ip="203.0.113.44", dst_port=8443,
                               device=f"{trial}-{name}", action="allow", bytes_sent=size))
                    for sec, size in zip(seconds, sizes, strict=True)]
            add(VOLUME, name, rows, expected)
    rng.shuffle(events)
    return events, labels


def audit():
    events, labels = scenarios()
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "independent.jsonl"
        output = Path(temp) / "report.json"
        reports = []
        for rows in (events, reversed(events)):
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            subprocess.run(
                [sys.executable, "-S", "-X", "utf8", "-m", "offline_detection",
                 "--input", source, "--output", output],
                cwd=ROOT, check=True, stdout=subprocess.DEVNULL, timeout=60,
            )
            reports.append(output.read_bytes())
    if reports[0] != reports[1]:
        raise AssertionError("Reversing the same JSONL rows changed the report")
    data = json.loads(reports[0])
    if data["errors"] or data["summary"]["accepted"] != len(events):
        raise AssertionError("Some labeled events were excluded")
    # Count exact evidence matches. An extra or incorrectly attributed
    # alert is a false positive, and every unmatched positive is a miss.
    actual = Counter((row["rule_id"], tuple(row["event_ids"])) for row in data["alerts"])
    triggered = {row["event_ids"][-1].split("/")[0] for row in data["alerts"]}
    holds = {item["event_ids"][-1] for item in data["deferred"] if item["rule_id"] == VOLUME}
    scores = {name: dict(tp=0, tn=0, fp=0, fn=0, held=0) for name in (PORTS, AUTH, VOLUME)}
    for key, (rule, expected, last) in labels.items():
        score = scores[rule]
        held = f"{key}/{last}" in holds
        if rule == VOLUME and held != (expected is None):
            raise AssertionError(f"Unexpected baseline eligibility for {key}")
        if expected is None:
            score["held"] += 1
        elif expected:
            match = (rule, tuple(f"{key}/{i}" for i in expected))
            if actual[match]:
                score["tp"] += 1
                actual[match] -= 1
            else:
                score["fn"] += 1
        elif key not in triggered:
            score["tn"] += 1
    for (rule, _), count in actual.items():
        scores[rule]["fp"] += count
    return {"rows": len(events), "cases": len(labels), "scores": scores}


class IndependentAudit(unittest.TestCase):
    def test_independent_cli_cases(self):
        result = audit()
        self.assertEqual(result["cases"], 600)
        self.assertEqual(result["scores"], {
            PORTS: dict(tp=80, tn=80, fp=0, fn=0, held=0),
            AUTH: dict(tp=100, tn=100, fp=0, fn=0, held=0),
            VOLUME: dict(tp=120, tn=60, fp=0, fn=0, held=60),
        })

    def test_large_window_preserves_one_microsecond(self):
        # Stress precision beyond the point where float seconds can distinguish
        # adjacent microseconds. This is separate from the default-rule score.
        span = 2**34
        start = datetime(1900, 1, 1, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            config = json.loads((ROOT / "offline_detection/rules.json").read_bytes())
            config[PORTS]["window_seconds"] = span
            config[AUTH].update(window_seconds=span, success_within_seconds=span)
            settings = folder / "config.json"
            settings.write_text(json.dumps(config), encoding="utf-8")
            source = folder / "precision.jsonl"
            output = folder / "report.json"
            for micros, expected in [(0, 1), (1, 0)]:
                with self.subTest(micros=micros):
                    last = start + timedelta(seconds=span, microseconds=micros)
                    entries = []
                    for index, stamp in enumerate([start, start, last]):
                        entries.append(dict(id=f"deny{index}", time=stamp.isoformat(), type="firewall",
                                            device="clock", src_ip="203.0.113.7", bytes_sent=0,
                                            action="deny", dst_port=63000 + index))
                    for index, stamp in enumerate([start, start, start, last]):
                        entries.append(dict(id=f"login{index}", time=stamp.isoformat(), type="auth",
                                            account="clock", result="success" if index == 3 else "failure"))
                    source.write_text("".join(json.dumps(row) + "\n" for row in entries), encoding="utf-8")
                    subprocess.run([sys.executable, "-X", "utf8", "-S", "-m", "offline_detection",
                                    "--input", source, "--config", settings, "--output", output],
                                   cwd=ROOT, check=True, stdout=subprocess.DEVNULL, timeout=30)
                    report = json.loads(output.read_bytes())
                    self.assertEqual(report["summary"]["accepted"], 7)
                    self.assertEqual(report["summary"]["alerts_by_rule"],
                                     {PORTS: expected, AUTH: expected, VOLUME: 0})


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
