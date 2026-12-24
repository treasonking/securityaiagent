"""Tiny in-memory format fixtures. No downloads, live capture, or private identifiers."""

import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from scripts.evaluate_public_logs import CONFIG, replay
from validation.ctu_minutes import packet_index, split_packets, timing_errors
from validation.public_log_scoring import port_case, score_login, score_network
from validation.public_logs import START, STOP, lanl_rows, verify_inputs, zeek_rows


HEADER = (b"#fields\tts\tid.orig_h\tid.resp_h\tid.orig_p\tid.resp_p\tproto\tconn_state"
          b"\tresp_pkts\tduration\torig_pkts\torig_ip_bytes\tlabel\n")


def flow(time, state="SF", port=80, size=100, count=1, duration="0", label="Benign"):
    return (f"{time}\t192.0.2.1\t192.0.2.2\t1200\t{port}\ttcp\t{state}"
            f"\t1\t{duration}\t{count}\t{size}\t{label}\n").encode()


def login(sec, status="Success", computer="C2", orientation="LogOn"):
    return f"{sec},U17@D,U17@D,C1,{computer},?,Network,{orientation},{status}\n".encode()


def auth_sample(*rows):
    lines = iter([b"cut\n", login(START - 61), *rows, login(STOP), b"partial"])
    return lanl_rows(lines, [f"{START},U17@D,C1,C2\n".encode(), f"{START+1},U17@D,C1,C3\n".encode()])


class PublicLogTests(unittest.TestCase):
    def test_no_reply_is_not_a_denial_and_labels_are_separate(self):
        sample = zeek_rows([HEADER, b"\n", flow(0, "REJ"), flow(1, "REJ", 81),
                            flow(2, "S0", 82), flow(30, "REJ", 83)], at_end=False)
        self.assertEqual(sample.counts["no_reply"], 1)
        self.assertEqual(sample.counts["blank"], 1)
        self.assertNotIn("192.0.2.", json.dumps(sample.events))
        self.assertNotIn("Benign", json.dumps(sample.events))
        report = replay(sample)
        stats, _ = score_network(sample, report)
        self.assertEqual(stats["ports"], {"alerts": 1, "max_distinct_30s": 3})
        self.assertEqual(port_case("malicious-malware-1", 1), "unscored_alert")
        self.assertEqual(port_case("malicious-portscan-1", 0), "fn")
        self.assertEqual(port_case("benign-user-traffic-1", 1), "fp")
        report["alerts"][0]["event_ids"][0] = "changed"
        with self.assertRaisesRegex(ValueError, "근거"):
            score_network(sample, report)

    def test_warmup_success_key_and_unknown_are_distinct(self):
        sample = auth_sample(login(START - 60, "Fail"), login(START - 20, "Fail"),
                             login(START - 10, "Fail"), login(START), login(START + 1))
        self.assertNotIn("U17", json.dumps(sample.events))
        self.assertEqual(sample.counts["unmatched_keys"], 1)
        self.assertEqual(sample.counts["warmup"], 3)
        score = score_login(sample, replay(sample))["success_events"]
        self.assertEqual((score["tp"], score["fn"], score["unknown_quiet"]), (1, 0, 1))
        self.assertIsNone(score["tn"])
        self.assertIsNone(score["fp"])

    def test_success_resets_history_and_same_second_failure_cannot_trigger_it(self):
        sample = auth_sample(login(START - 5, "Fail"), login(START - 4), login(START - 3, "Fail"),
                             login(START - 2, "Fail"), login(START, "Fail"), login(START),
                             login(START + 1, orientation="LogOff"))
        score = score_login(sample, replay(sample))["success_events"]
        self.assertEqual(score["fn_one_or_two"], 1)
        self.assertEqual(sample.counts["outside_profile"], 1)

    def test_ambiguous_label_or_incomplete_hour_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "여러 개"):
            auth_sample(login(START), login(START))
        with self.assertRaisesRegex(ValueError, "구간"):
            lanl_rows(iter([b"cut\n", login(START), login(STOP)]), [])

    def test_flow_spanning_two_minutes_reproduces_missed_spike(self):
        rows = [HEADER, flow(0), flow(60), flow(120),
                flow(179, count=2, size=380, duration="1", label="Malicious")]
        sample = zeek_rows(rows, at_end=False)
        key, _, _ = sample.connections[sample.events[0]["id"]]
        index = {key: [(t * 1_000_000, n) for t, n in
                       [(0, 100), (60, 100), (120, 100), (179, 40), (180, 340)]]}
        corrected = split_packets(sample, index)
        self.assertEqual(corrected.counts["ip_bytes"], 680)
        _, start = score_network(sample, replay(sample))
        stats, actual = score_network(corrected, replay(corrected))
        self.assertEqual(stats["volume"]["tp"], 1)
        self.assertEqual(stats["volume"]["unscored_held"], 1)
        self.assertEqual(timing_errors(actual, start)["reference_alert_estimate_absent"], 1)
        end = zeek_rows(rows, at_end=True)
        self.assertEqual(end.events[-1]["time"], corrected.events[-1]["time"])
        report = replay(corrected)
        report["alerts"][0]["observed"]["current_bytes"] = 339
        with self.assertRaisesRegex(ValueError, "합계"):
            score_network(corrected, report)
        # The 40 bytes at t=179 raise the exact threshold to 100+100+140.
        below = zeek_rows(rows[:-1] + [flow(179, count=2, size=370, duration="1",
                                          label="Malicious")], at_end=False)
        index[key][-1] = (180_000_000, 330)
        packets = split_packets(below, index)
        self.assertEqual(score_network(packets, replay(packets))[0]["volume"]["fn_below_ratio"], 1)

    def test_metadata_mismatch_or_double_use_is_rejected(self):
        sample = zeek_rows([HEADER, flow(1), flow(1)], at_end=False)
        key, stamp, _ = next(iter(sample.connections.values()))
        for packets in ([], [(stamp, 99)], [(stamp + 1, 100)], [(stamp, 100)]):
            with self.assertRaises(ValueError):
                split_packets(sample, {key: packets})

    def test_capture_reads_only_matching_direction_and_ip_length(self):
        header = struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        src, dst = bytes([192, 0, 2, 1]), bytes([192, 0, 2, 2])
        frame = (bytes(12) + b"\x08\x00\x45\x00\x00\x64" + bytes(5) + b"\x06" + bytes(2)
                 + src + dst + struct.pack("!HH", 1200, 80) + bytes(76))
        data = header + struct.pack("<IIII", 10, 23, len(frame), len(frame)) + frame
        key = src, dst, 1200, 80, 6
        self.assertEqual(packet_index(io.BytesIO(data), {key}), {key: [(10000023, 100)]})
        self.assertFalse(packet_index(io.BytesIO(data), {(dst, src, 80, 1200, 6)}))

    def test_no_imputation_of_mixed_labels_missing_duration_or_holds(self):
        sample = zeek_rows([HEADER, flow(0, duration="-"), flow(1, label="Background"),
                            flow(60), flow(120), flow(180, size=300), flow(181, label="Malicious")],
                           at_end=False)
        self.assertEqual(sample.counts["missing_duration"], 1)
        score = score_network(sample, replay(sample))[0]["volume"]
        self.assertEqual((score["unscored_held"], score["held_negative"], score["unscored_alert"]), (1, 2, 1))
        self.assertEqual(sum(score[k] for k in ("tp", "fp", "fn", "tn")), 0)

    def test_unknown_inputs_rejected_before_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "pcap.zip").write_bytes(b"unverified")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify_inputs(folder, CONFIG.parent)

    def test_timing_comparison_separates_unavailable_minutes(self):
        counts = timing_errors({1: "alert", 2: "quiet", 3: "alert", 4: "held"},
                               {1: "quiet", 2: "alert", 4: "alert"})
        self.assertEqual((counts["fn"], counts["fp"]), (1, 1))
        self.assertEqual(counts["reference_alert_estimate_absent"], 1)
        self.assertEqual(counts["reference_held_estimate_alert"], 1)
