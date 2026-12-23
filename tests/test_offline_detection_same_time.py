"""Fixed expectations for the same-timestamp CLI stress test."""

import json
import tempfile
import unittest
from pathlib import Path

from offline_detection.__main__ import save_report
from offline_detection.engine import open_report
from scripts.benchmark_same_time import ROOT, generate, verify


class SameTimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "input.jsonl"
        self.output = Path(directory.name) / "output.json"

    def analyze(self, case, order):
        generate(self.source, case, 5000, order)
        with open_report(self.source, ROOT / "offline_detection/rules.json") as report:
            save_report(report, self.output)
        return verify(self.output, case, 5000)

    def test_last_distinct_port_links_every_event_in_both_orders(self):
        ordered = self.analyze("ports", "ordered")
        self.assertEqual(ordered["summary"]["alerts"], 1)
        self.assertEqual(ordered["checked_ids"], {"event_ids": 5000})
        original = self.source.read_bytes()
        self.assertEqual(ordered, self.analyze("ports", "shuffled"))
        self.assertNotEqual(original, self.source.read_bytes())

    def test_login_success_in_last_physical_row_is_not_later_in_time(self):
        ordered = self.analyze("login", "ordered")
        events = [json.loads(line) for line in self.source.read_bytes().splitlines()]
        self.assertEqual({e["account"] for e in events}, {"single"})
        self.assertEqual(len({e["time"] for e in events}), 1)
        self.assertTrue(all(e["result"] == "failure" for e in events[:-1]))
        self.assertEqual(events[-1]["result"], "success")
        self.assertEqual(ordered["summary"]["alerts"], 0)
        self.assertEqual(ordered["checked_ids"], {})
        self.assertEqual(ordered, self.analyze("login", "shuffled"))

    def test_one_bucket_is_held_and_keeps_every_current_id(self):
        result = self.analyze("outbound", "ordered")
        self.assertEqual(result["summary"]["deferred"], 1)
        self.assertEqual(result["checked_ids"], {"event_ids": 5000, "current_event_ids": 5000})
        self.assertEqual(result, self.analyze("outbound", "shuffled"))

    def test_verifier_rejects_repeated_and_missing_ids_inside_a_page(self):
        self.analyze("ports", "ordered")
        data = self.output.read_bytes()
        for replacement in (b'"ports-00002499",', b""):
            with self.subTest(replacement=replacement):
                self.output.write_bytes(data.replace(b'"ports-00002500",', replacement, 1))
                with self.assertRaisesRegex(ValueError, "event_ids mismatch at index 2500"):
                    verify(self.output, "ports", 5000)

    def test_verifier_checks_current_ids_independently(self):
        self.analyze("outbound", "shuffled")
        data = self.output.read_bytes()
        prefix, key, suffix = data.partition(b'"current_event_ids": [')
        self.output.write_bytes(prefix + key + suffix.replace(b"outbound-00004999", b"outbound-00004998"))
        with self.assertRaisesRegex(ValueError, "current_event_ids mismatch at index 4999"):
            verify(self.output, "outbound", 5000)
