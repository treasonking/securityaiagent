"""Independent cases, the archived baseline, and read-only saved-report review."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from offline_detection.report_reader import select
from scripts import evaluate_offline_detection as evaluation


ROOT = Path(__file__).resolve().parents[1]
INITIAL = ROOT / "reports/offline_detection_evaluation_20261224"
REPORT = INITIAL / "report.json"


class CommandCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def cli(self, *args, module="offline_detection", status=0):
        p = subprocess.run([sys.executable, "-X", "utf8", "-S", "-m", module, *args],
                           cwd=ROOT, capture_output=True, encoding="utf8", timeout=30)
        self.assertEqual(p.returncode, status, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout if not status else p.stderr


class FrozenEvaluationTests(CommandCase):
    def test_sealed_inputs_and_distribution(self):
        cases = json.loads(evaluation.LABELS.read_bytes())
        for path, expected in evaluation.PINNED.items():
            self.assertEqual(evaluation.digest(path), expected)
        self.assertEqual(len({c["id"] for c in cases}), 30)
        for rule, counts in [("denied_ports", dict(alert=5, normal=5)),
                             ("login_after_failures", dict(alert=5, normal=5)),
                             ("outbound_spike", dict(alert=4, normal=4, deferred=2))]:
            self.assertEqual(Counter(c["expected"] for c in cases if c["rule"] == rule), counts)
        self.assertTrue(all(c["focus"].startswith(c["id"] + "-") and c["reason"] for c in cases))

    def test_cli_rescores_original_unchanged_and_refuses_overwrite(self):
        run = self.folder / "new"
        module = "scripts.evaluate_offline_detection"
        printed = self.cli("--output-dir", run, module=module)
        self.assertIn("산출 불가", printed)
        self.assertEqual(evaluation.digest(run / "report.json"), evaluation.digest(REPORT))
        actual = json.loads((run / "evaluation.json").read_bytes())
        initial = json.loads((INITIAL / "evaluation.json").read_bytes())
        for key in ("metrics", "cases", "config", "report_sha256_lf", "summary"):
            self.assertEqual(actual[key], initial[key])
        self.assertEqual(actual["mismatches"], 0)
        self.assertEqual(actual["summary"]["deferred"], 34)
        for rule, n, holds in [("denied_ports", 5, 0), ("login_after_failures", 5, 0),
                               ("outbound_spike", 4, 2), ("all", 14, 2)]:
            m = actual["metrics"][rule]
            self.assertEqual((m["tp"], m["fp"], m["fn"], m["tn"], m["hold_matches"]),
                             (n, 0, 0, n, holds))
        original = (run / "evaluation.json").read_bytes()
        self.assertIn("기존 결과", self.cli("--output-dir", run, module=module, status=2))
        self.assertEqual((run / "evaluation.json").read_bytes(), original)

    def test_false_positive_miss_evidence_and_hold_disagreements_are_visible(self):
        cases = json.loads(evaluation.LABELS.read_bytes())
        events = [json.loads(line) for line in evaluation.INPUT.read_bytes().splitlines()]
        report = json.loads(REPORT.read_bytes())
        # Change only this in-memory copy, never the input or the labels.
        report["alerts"][0]["event_ids"] = ["P06-1", "P06-2"]
        report["alerts"][1]["event_ids"].pop(0)
        report["deferred"].pop()
        results = evaluation.compare(report, cases, events)
        bad = {r["id"]: r for r in results if r["issues"]}
        self.assertEqual(set(bad), {"P01", "P02", "P06", "V10"})
        self.assertIn("근거 ID", bad["P02"]["issues"][0])
        m = evaluation.metrics(results)
        self.assertEqual((m["fp"], m["fn"], m["tn"]), (1, 1, 13))
        self.assertEqual((m["hold_matches"], m["hold_mismatches"]), (1, 1))

    def test_zero_denominators_and_holds_are_not_negatives(self):
        m = evaluation.metrics([{"expected": "normal", "actual": "deferred"}])
        self.assertEqual(m["tn"], 0)
        self.assertEqual(m["hold_mismatches"], 1)
        for key in ("precision", "recall", "hold_match_rate"):
            self.assertEqual(m[key], "산출 불가")


class AlertDetailTests(CommandCase):
    def test_real_saved_alerts_have_three_distinct_explanations(self):
        original = REPORT.read_bytes()
        for number, texts in [
            (1, ["denied_ports", "192.0.2.10", "포트 3종", "30초", "P01-3"]),
            (6, ["login_after_failures", "north-01", "실패 3회", "1.0초 후 성공", "A01-4"]),
            (11, ["outbound_spike", "평균 120.0바이트", "현재 360바이트", "3배", "V01-4"]),
        ]:
            out = self.cli("--report", REPORT, "--alert", str(number))
            for text in ["관측 시간", "설정 임계값", "판정 이유", "근거 이벤트 ID", *texts]:
                self.assertIn(text, out)
        self.assertEqual(REPORT.read_bytes(), original)

    def test_normal_report_explains_warmup_and_explicit_hold(self):
        report = self.folder / "normal.json"
        self.cli("--input", ROOT / "offline_detection/samples/normal.jsonl", "--output", report)
        message = self.cli("--report", report)
        self.assertIn("경보가 없습니다", message)
        self.assertIn("보류 3건", message)
        self.assertIn("--deferred 1", message)
        held = self.cli("--report", REPORT, "--deferred", "34")
        self.assertIn("north-10", held)
        self.assertIn("기준선 표본 부족", held)
        self.assertIn("3개 중 2개", held)
        self.assertIn("V10-5", held)

    def test_bad_selection_or_report_returns_actionable_error(self):
        for option, index, why in [("--alert", "0", "1부터"), ("--deferred", "35", "1~34"),
                                   ("--alert", "15", "1~14"), ("--alert", "xyz", "정수")]:
            self.assertIn(why, self.cli("--report", REPORT, option, index, status=2))
        broken = self.folder / "broken.json"
        broken.write_bytes(b'{"alerts":[{"event_ids":["incomplete')
        self.assertIn("보고서", self.cli("--report", broken, status=2))
        broken.write_bytes(b'{"alerts":[],"deferred":[]}')
        self.assertIn("보류도 없습니다", self.cli("--report", broken))
        self.assertIn("보류 항목이 없습니다", self.cli("--report", broken, "--deferred", "1", status=2))

    def test_read_only_mode_rejects_write_or_configuration_options(self):
        report = self.folder / "saved.json"
        report.write_bytes(REPORT.read_bytes())
        for extra in [("--output", report), ("--config", evaluation.CONFIG), ("--input", evaluation.INPUT),
                      ("--alert", "1", "--deferred", "1")]:
            self.cli("--report", report, *extra, status=2)
            self.assertEqual(report.read_bytes(), REPORT.read_bytes())

    def test_show_only_first_twenty_even_with_compact_json_and_two_arrays(self):
        item = json.loads(REPORT.read_bytes())["alerts"][10]
        item["event_ids"] = [f"evt-{i:05}" for i in range(25001)]
        item["observed"]["current_event_ids"] = item["event_ids"][3:]
        item["criteria"]["multiplier"] = 2.5
        payload = json.dumps({"alerts": [item]}, separators=(",", ":"))
        report = self.folder / "large.json"
        report.write_text(payload, encoding="utf8")
        text = self.cli("--report", report)
        self.assertIn("총 25,001개", text)
        self.assertIn("24,981개 생략", text)
        self.assertEqual(text.count("evt-"), 20)
        self.assertIn("evt-00019", text)
        self.assertNotIn("evt-00020", text)
        self.assertIn("2.5배", text)
        self.assertLess(len(text), 1000)

    def test_reader_preserves_escaped_ids_across_chunk_boundaries(self):
        class SmallReads(io.StringIO):
            def read(self, size=-1):
                if not 0 < size <= 7:
                    raise AssertionError("unbounded read")
                return super().read(size)

        item = json.loads(REPORT.read_bytes())["alerts"][5]
        item["event_ids"][0] = '기록"\\한'
        item["observed"]["seconds_since_last_failure"] = 0.000001
        with patch("offline_detection.report_reader._CHUNK", 7):
            chosen, _ = select(SmallReads(json.dumps({"alerts": [item]})), "alerts", 1)
        self.assertEqual(chosen["event_ids"].first, item["event_ids"])
        self.assertEqual(chosen["observed"]["seconds_since_last_failure"], 0.000001)
