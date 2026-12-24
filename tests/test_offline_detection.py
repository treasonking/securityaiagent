"""Independent acceptance cases for the stdlib-only, offline JSONL CLI."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from offline_detection.__main__ import save_report
from offline_detection.engine import analyze, open_report
from scripts.benchmark_offline_detection import expected_alerts, generate


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "offline_detection" / "samples"
CONFIG = ROOT / "offline_detection" / "rules.json"

# Hand-calculated from the exercise, independent of the engine and report.
# D1..D3 span 30 seconds, L1..L4 span 60 seconds, B1..B4 average 100.
EXPECTED = {
    "denied_ports": ["D1", "D2", "D3"],
    "login_after_failures": ["L1", "L2", "L3", "L4"],
    "outbound_spike": ["B1", "B2", "B3", "B4", "B5", "B6"],
}


class CommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.report = self.folder / "report.json"

    def run_cli(self, source, config=CONFIG, output=None, status=0):
        result = subprocess.run(
            [sys.executable, "-S", "-X", "utf8", "-m", "offline_detection",
             "--input", source, "--config", config, "--output", output or self.report],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def test_exercise_and_repeatability(self):
        first = self.run_cli(SAMPLES / "exercise.jsonl")
        self.assertFalse(first.stderr)
        original = self.report.read_bytes()
        result = json.loads(original)
        self.assertEqual(result["summary"]["accepted"], 18)
        self.assertEqual(result["summary"]["excluded"], 0)
        self.assertEqual(result["summary"]["alerts_by_rule"], dict.fromkeys(EXPECTED, 1))
        self.assertEqual(len(result["alerts"]), 3)
        self.assertEqual({a["rule_id"]: a["event_ids"] for a in result["alerts"]}, EXPECTED)
        self.assertEqual([item["event_ids"][-1] for item in result["deferred"]], ["B1", "B2", "B3"])
        self.assertIn("판정 보류", first.stdout)
        self.run_cli(SAMPLES / "exercise.jsonl")
        self.assertEqual(original, self.report.read_bytes())

    def test_normal(self):
        self.run_cli(SAMPLES / "normal.jsonl")
        result = json.loads(self.report.read_bytes())
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["summary"]["accepted"], 8)
        self.assertEqual(len(result["deferred"]), 3)

    def test_file_wide_shuffle_preserves_evidence_and_report_bytes(self):
        source = self.folder / "ordered-or-shuffled.jsonl"
        reports = []
        for order in ("ordered", "shuffled"):
            generate(source, 10, order)
            self.run_cli(source)
            reports.append(self.report.read_bytes())
            result = json.loads(reports[-1])
            self.assertEqual(result["summary"]["accepted"], 10000)
            self.assertEqual(sorted((a["rule_id"], a["event_ids"]) for a in result["alerts"]),
                             expected_alerts(10))
        self.assertEqual(reports[0], reports[1])

    def test_concentrated_cli_streams_full_evidence_in_both_orders(self):
        source = self.folder / "concentrated.jsonl"
        expected = expected_alerts(22, "concentrated")
        self.assertEqual([len(ids) for _, ids in expected], [6000, 6000, 7000])
        for order in ("ordered", "shuffled"):
            generate(source, 22, order, "concentrated")
            self.run_cli(source)
            data = self.report.read_bytes()
            result = json.loads(data)
            self.assertEqual(result["summary"]["accepted"], 22000)
            self.assertEqual(result["summary"]["deferred"], 3)
            self.assertEqual(sorted((a["rule_id"], a["event_ids"]) for a in result["alerts"]), expected)
            volume = next(a for a in result["alerts"] if a["rule_id"] == "outbound_spike")
            self.assertEqual(volume["observed"]["current_event_ids"], expected[-1][1][1000:])
            self.assertEqual(volume["observed"]["current_bytes"], 240000)
            self.assertEqual(volume["observed"]["baseline_bytes"], [10000] * 4)
            if order == "ordered":
                reference = data
            else:
                self.assertEqual(reference, data)
        full = analyze(source, CONFIG)
        self.assertEqual(data, (json.dumps(full, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())

    def test_streamed_current_bucket_starts_after_multiple_pages(self):
        source = self.folder / "large-baseline.jsonl"
        prior = [flow(f"prior-{i:05}", 0, size=0) for i in range(4300)]
        current = ['전송-"a"', "전송-\\b"]
        events = prior + [flow("b", 60, size=100), flow("c", 120, size=100),
                          flow(current[0], 180, size=100), flow(current[1], 181, size=100)]
        source.write_text("".join(json.dumps(row) + "\n" for row in reversed(events)), encoding="utf-8")
        self.run_cli(source)
        data = json.loads(self.report.read_bytes())
        alert, = data["alerts"]
        self.assertEqual(alert["event_ids"], [r["id"] for r in events])
        self.assertEqual(alert["observed"]["current_event_ids"], current)
        self.assertEqual(data["deferred"][0]["observed"]["current_event_ids"],
                         [r["id"] for r in prior])

    def test_late_conflict_removes_early_trigger_and_preserves_error_order(self):
        rows = [flow("one", 0, 20), flow("two", 1, 21), flow("three", 2, 22),
                flow("three", 2, 22), {"missing": "fields"}]
        rows.extend(login(f"later-{i}", i, "success") for i in range(5000))
        rows.extend([flow("three", 2, 22, device="changed"), flow("three", 2, 22)])
        source = self.folder / "late.jsonl"
        source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.run_cli(source)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["alerts"], [])
        self.assertEqual(report["summary"]["accepted"], 5002)
        self.assertEqual([e["line"] for e in report["errors"]], [3, 4, 5, 5006, 5007])
        self.assertEqual(report["errors"][1]["reason"], "중복 ID (최초 3행)")

    def test_equal_end_times_use_evidence_order_and_keep_pretty_json(self):
        rows = []
        for label, ip in [("한글", "192.0.2.1"), ("alpha", "192.0.2.2")]:
            rows.extend(flow(f"{label}-{i}", i, 100 + i, ip=ip) for i in range(3))
        source = self.folder / "equal.jsonl"
        source.write_text("".join(json.dumps(row) + "\n" for row in reversed(rows)), encoding="utf-8")
        self.run_cli(source)
        report = analyze(source, CONFIG)
        self.assertEqual([item["event_ids"][0] for item in report["alerts"]], ["alpha-0", "한글-0"])
        expected = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        self.assertEqual(self.report.read_bytes(), expected.encode("utf-8"))

    def test_report_failure_closes_scratch_database_and_preserves_previous_file(self):
        self.report.write_bytes(b"existing")
        with self.assertRaises(sqlite3.OperationalError):
            with open_report(SAMPLES / "exercise.jsonl", CONFIG) as report:
                with patch.object(report, "rows", side_effect=sqlite3.OperationalError("read failed")):
                    save_report(report, self.report)
        self.assertEqual(self.report.read_bytes(), b"existing")
        self.assertEqual(list(self.folder.glob(".offline-*.tmp")), [])
        with self.assertRaises(sqlite3.ProgrammingError):
            report.db.execute("SELECT 1")

    def test_cli_skips_invalid_json_and_reports_physical_lines(self):
        source = self.folder / "bad.jsonl"
        rows = (SAMPLES / "exercise.jsonl").read_bytes().splitlines()
        rows.insert(1, b'{"malformed": ')
        rows.insert(3, rows[0])
        rows.insert(4, b"\xff")
        source.write_bytes(b"\n".join(rows))
        original = source.read_bytes()
        result = self.run_cli(source)
        self.assertIn("2행 제외 · JSON 구문 오류", result.stderr)
        self.assertIn("4행 제외 · 중복 ID", result.stderr)
        self.assertIn("5행 제외 · UTF-8", result.stderr)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["summary"]["excluded"], 3)
        self.assertEqual(report["summary"]["accepted"], 18)
        self.assertEqual([row["line"] for row in report["errors"]], [2, 4, 5])
        self.assertEqual({a["rule_id"]: a["event_ids"] for a in report["alerts"]}, EXPECTED)
        self.assertEqual(source.read_bytes(), original)

    def test_cli_preserves_output_on_bad_config_and_rejects_input_as_output(self):
        config = self.folder / "invalid.json"
        settings = json.loads(CONFIG.read_bytes())
        settings["outbound_spike"]["min_samples"] = 5
        config.write_text(json.dumps(settings), encoding="utf-8")
        self.report.write_bytes(b"existing")
        result = self.run_cli(SAMPLES / "normal.jsonl", config=config, status=2)
        self.assertIn("min_samples", result.stderr)
        self.assertEqual(self.report.read_bytes(), b"existing")
        source = self.folder / "input.jsonl"
        source.write_bytes((SAMPLES / "exercise.jsonl").read_bytes())
        original = source.read_bytes()
        self.run_cli(source, output=source, status=2)
        self.assertEqual(source.read_bytes(), original)


def login(event_id, seconds, result="failure", account="alpha"):
    return {"type": "auth", "id": event_id, "time": timestamp(seconds),
            "account": account, "result": result}


def flow(event_id, seconds, port=80, *, size=None, device="lab", ip="192.0.2.1"):
    return {"type": "firewall", "id": event_id, "time": timestamp(seconds),
            "device": device, "src_ip": ip, "dst_port": port,
            "action": "deny" if size is None else "allow",
            "bytes_sent": 0 if size is None else size}


def timestamp(seconds):
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)).isoformat()


class RuleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.config = json.loads(CONFIG.read_bytes())

    def evaluate(self, events):
        settings = self.folder / "rules.json"
        settings.write_text(json.dumps(self.config), encoding="utf-8")
        source = self.folder / "events.jsonl"
        source.write_text("".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")
        return analyze(source, settings)

    def test_shuffled_order_timezones_and_review_fields(self):
        events = [json.loads(line) for line in (SAMPLES / "exercise.jsonl").read_bytes().splitlines()]
        report = self.evaluate(events)
        self.assertEqual(report, self.evaluate(reversed(events)))
        for alert in report["alerts"]:
            self.assertEqual(alert["criteria"], self.config[alert["rule_id"]])
            self.assertLessEqual(alert["start"], alert["end"])
            self.assertEqual(alert["event_ids"], EXPECTED[alert["rule_id"]])
        ports, auth, volume = report["alerts"]
        self.assertEqual(ports["observed"]["ports"], [80, 443, 8080])
        self.assertEqual(ports["start"], "2026-01-01T09:00:10.000000Z")
        self.assertEqual(ports["end"], "2026-01-01T09:00:40.000000Z")
        self.assertEqual(auth["observed"]["failures"], 3)
        self.assertEqual(auth["observed"]["seconds_since_last_failure"], 10)
        self.assertEqual(volume["observed"]["baseline_bytes"], [100, 120, 80, 100])
        self.assertEqual(volume["observed"]["current_event_ids"], ["B5", "B6"])
        self.assertEqual(volume["observed"]["current_bytes"], 350)
        self.assertEqual(volume["observed"]["mean_bytes"], 100)
        self.assertEqual(volume["observed"]["threshold_bytes"], 300)

    def test_distinct_ports_inclusive_window_and_rearm(self):
        events = [flow("d1", 0, 80), flow("d2", 1, 443), flow("repeat", 2, 443),
                  flow("other", 3, 22, ip="192.0.2.2"), flow("allowed", 4, 22, size=10),
                  flow("d3", 30, 22), flow("more", 30, 53),
                  flow("new1", 61, 80), flow("new2", 62, 443), flow("new3", 63, 22)]
        alerts = self.evaluate(events)["alerts"]
        self.assertEqual([a["event_ids"] for a in alerts],
                         [["d1", "d2", "repeat", "d3"], ["new1", "new2", "new3"]])
        events[5]["time"] = timestamp(30.000001)
        self.assertEqual(self.evaluate(events[:6])["alerts"], [])

    def test_spilled_pages_expire_without_losing_live_rows_or_reusing_ids(self):
        old = [flow(f"x{i:05}", 0, 80) for i in range(4300)]
        keep = [flow(f"y{i:05}", 1, 443) for i in range(2300)]
        new = [flow("a", 31, 22), flow("b", 31, 53)]
        # At 31s every x has expired, every y is exactly on the boundary.
        events = old + keep + new + [flow("c", 70, 1), flow("d", 71, 2), flow("e", 72, 3)]
        result = self.evaluate(reversed(events))
        self.assertEqual([a["event_ids"] for a in result["alerts"]],
                         [[row["id"] for row in keep + new], ["c", "d", "e"]])

    def test_dense_login_reset_and_account_change_discard_pending_pages(self):
        events = [login(f"f{i:05}", 0) for i in range(5000)]
        events += [login("late", 11, "success"), login("after", 12), login("ok", 13, "success")]
        events += [login(f"g{i:05}", 13, account="bravo") for i in range(5000)]
        events += [login(f"h{i}", 14, account="charlie") for i in range(3)]
        events.append(login("end", 15, "success", "charlie"))
        result = self.evaluate(events)
        self.assertEqual([a["event_ids"] for a in result["alerts"]], [["h0", "h1", "h2", "end"]])

    def test_utc_buckets_before_epoch_and_subsecond_offsets(self):
        stamps = ["1969-12-31T23:57:00Z", "1969-12-31T23:58:00+00:00",
                  "1970-01-01T08:59:59.999999+09:00", "1970-01-01T00:00:00Z"]
        events = [flow(str(i), 0, size=300 if i == 3 else 100) | {"time": stamp}
                  for i, stamp in enumerate(stamps)]
        alert, = self.evaluate(reversed(events))["alerts"]
        self.assertEqual(alert["event_ids"], ["0", "1", "2", "3"])
        self.assertEqual(alert["observed"]["current_event_ids"], ["3"])

    def test_auth_success_resets_and_accounts_are_separate(self):
        events = [login("f1", 0), login("f2", 1), login("other", 2, account="beta"),
                  login("ok", 3, "success"), login("f3", 4), login("ok2", 5, "success")]
        self.assertEqual(self.evaluate(events)["alerts"], [])
        further = [login("a", 6), login("b", 7), login("c", 8),
                   login("d", 9, "success"), login("e", 10, "success")]
        self.assertEqual([a["event_ids"] for a in self.evaluate(events + further)["alerts"]],
                         [["a", "b", "c", "d"]])

    def test_auth_window_gap_and_equal_timestamp(self):
        for first, last, expected in [(0, 50, 1), (-0.000001, 50, 0), (0, 49.999999, 0), (0, 60, 0)]:
            with self.subTest(first=first, last=last):
                log = [login("a", first), login("b", 10), login("c", last), login("z", 60, "success")]
                self.assertEqual(len(self.evaluate(log)["alerts"]), expected)

    def test_baseline_threshold_current_bucket_and_device_isolation(self):
        history = [flow(f"b{index}", 60 * index, size=100) for index in range(3)]
        observations = [flow("split1", 180, size=150), flow("split2", 239, size=150),
                        flow("unrelated", 181, size=9000, device="other")]
        report = self.evaluate(history + observations)
        self.assertEqual(len(report["alerts"]), 1)
        alert = report["alerts"][0]
        self.assertEqual(alert["event_ids"], ["b0", "b1", "b2", "split1", "split2"])
        self.assertEqual(alert["observed"]["baseline_samples"], 3)
        self.assertEqual(report["deferred"][-1]["event_ids"], ["unrelated"])
        observations[1]["bytes_sent"] = 149
        self.assertEqual(self.evaluate(history + observations)["alerts"], [])

    def test_missing_intervals_expire_and_holds_are_not_alerts(self):
        history = [flow("a", 0, size=10), flow("b", 60, size=10), flow("c", 120, size=10)]
        report = self.evaluate(history + [flow("late", 300, size=100000)])
        self.assertEqual(report["alerts"], [])
        hold = report["deferred"][-1]
        self.assertEqual(hold["event_ids"], ["b", "c", "late"])
        self.assertEqual(hold["observed"]["baseline_samples"], 2)
        self.assertIsNone(hold["observed"]["threshold_bytes"])
        self.assertIn("판정 보류", hold["reason"])

    def test_explicit_zero_is_a_sample_and_minimum_bytes_still_applies(self):
        zeroes = [flow(str(i), i * 60, size=0) for i in range(3)]
        self.assertEqual(self.evaluate(zeroes + [flow("small", 180, size=99)])["alerts"], [])
        alert, = self.evaluate(zeroes + [flow("hit", 180, size=100)])["alerts"]
        self.assertEqual(alert["observed"]["mean_bytes"], 0)
        self.assertEqual(alert["observed"]["threshold_bytes"], 100)

    def test_config_changes_thresholds_and_windows(self):
        self.config["denied_ports"].update(window_seconds=2, min_distinct_ports=2)
        self.config["login_after_failures"].update(window_seconds=5, min_failures=1, success_within_seconds=2)
        self.config["outbound_spike"].update(bucket_seconds=10, history_buckets=2,
                                              min_samples=2, multiplier=1.5, min_bytes=1)
        events = [flow("a", 0, 1), flow("b", 2, 2), login("c", 3), login("d", 5, "success"),
                  flow("p", 0, size=2), flow("q", 10, size=4), flow("r", 20, size=5)]
        report = self.evaluate(events)
        self.assertEqual(report["summary"]["alerts_by_rule"], dict.fromkeys(EXPECTED, 1))
        self.assertEqual(report["alerts"][-1]["observed"]["threshold_bytes"], 5)

    def test_identical_id_does_not_inflate_and_conflicting_id_is_quarantined(self):
        events = [login("a", 0), login("a", 0), login("b", 1), login("c", 2, "success")]
        result = self.evaluate(events)
        self.assertEqual(result["summary"]["accepted"], 3)
        self.assertEqual(result["errors"][0]["line"], 2)
        self.assertEqual(result["alerts"], [])
        conflict = [flow("same", 1, 22), flow("d2", 2, 80), flow("d3", 3, 443), login("same", 4)]
        result = self.evaluate(conflict)
        self.assertEqual([error["line"] for error in result["errors"]], [1, 4])
        self.assertEqual(result["summary"]["accepted"], 2)
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["alerts"], self.evaluate(reversed(conflict))["alerts"])

    def test_invalid_rows_do_not_enter_rules(self):
        invalid = [login("bad", 1) | {"time": "2026-01-01T00:00:00"},
                   login("bad", 1) | {"time": "2026-01-01T00:00:00+00:60"},
                   flow("bad", 2, port=True), flow("bad", 3, size=-1),
                   flow("bad", 4, ip="example.invalid"), login("", 0), [], None]
        result = self.evaluate(invalid + [login("valid", 7)])
        self.assertEqual(result["summary"]["excluded"], len(invalid))
        self.assertEqual(result["summary"]["accepted"], 1)
        self.assertEqual([row["line"] for row in result["errors"]], list(range(1, len(invalid) + 1)))


if __name__ == "__main__":
    unittest.main()
