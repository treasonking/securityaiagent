"""Replay pinned public logs offline. Only aggregate counts survive the run."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from validation.ctu_minutes import by_packet, timing_errors
from validation.public_log_scoring import port_case, score_login, score_network
from validation.public_logs import (
    BASE, CODE_HASH, FILES, RULES_HASH, START, STOP, authentication, captures, verify_inputs,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "offline_detection/rules.json"


def replay(sample):
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "events.jsonl"
        report = Path(tmp) / "report.json"
        with source.open("w", encoding="utf-8", newline="\n") as out:
            for row in sample.events:
                out.write(json.dumps(row) + "\n")
        subprocess.run([sys.executable, "-X", "utf8", "-S", "-m", "offline_detection",
                        "--input", source, "--config", CONFIG, "--output", report],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        return json.loads(report.read_text(encoding="utf-8"))


def network(folder, mode):
    totals = Counter(tp=0, fp=0, fn=0, tn=0)
    volume = Counter()
    coverage = Counter()
    details = {}
    minutes = {}
    for name, sample in captures(folder, at_end=mode == "end"):
        if mode == "packet":
            sample = by_packet(folder, name, sample)
        stats, decisions = score_network(sample, replay(sample))
        details[name] = stats
        if mode == "packet":
            del stats["ports"]
        else:
            totals[port_case(name, stats["ports"]["alerts"])] += 1
        volume.update(stats["volume"])
        coverage.update(stats["coverage"])
        minutes.update({(name, *key): v for key, v in decisions.items()})
    result = {"coverage": dict(coverage), "captures": details, "volume_label_proxy": dict(volume)}
    if mode != "packet":
        result["port_scan_captures"] = dict(totals)
    return result, minutes


def evaluate(folder):
    verify_inputs(folder, CONFIG.parent)
    original, start = network(folder, "start")
    end_projection, end = network(folder, "end")
    corrected, reference = network(folder, "packet")
    before = {key for key, state in start.items() if state == "alert"}
    after = {key for key, state in end.items() if state == "alert"}
    auth = authentication(folder)
    return {
        "baseline": BASE, "source_sha256": FILES, "detector_sha256": CODE_HASH,
        "rules_sha256": RULES_HASH, "rules": json.loads(CONFIG.read_text(encoding="utf-8")),
        "ctu_start": original, "ctu_end": end_projection, "ctu_packet": corrected,
        "timing_errors": {"start": timing_errors(reference, start), "end": timing_errors(reference, end)},
        "volume_alert_minutes": {"both": len(before & after), "start_only": len(before - after),
                                 "end_only": len(after - before)},
        "lanl": {"start_second": START, "stop_exclusive": STOP,
                 **score_login(auth, replay(auth))},
    }


def main():
    parser = argparse.ArgumentParser(description="공개 CTU·LANL 파일을 로컬에서 재생하고 집계만 저장")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if any(str(p).startswith(("//", "\\\\")) for p in (args.data_dir, args.output)):
            raise ValueError("로컬 경로를 사용하세요")
        if args.output.exists():
            raise ValueError("새 집계 파일을 지정하세요")
        result = evaluate(args.data_dir)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(result, out, ensure_ascii=False, indent=2, sort_keys=True)
            out.write("\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"평가 중단 · {exc}", file=sys.stderr)
        return 2
    print("CTU 포트스캔 캡처", result["ctu_end"]["port_scan_captures"])
    print("LANL 인증 성공 (미표기 정상 여부 미확인)", result["lanl"]["success_events"])
    for key in ("ctu_start", "ctu_end", "ctu_packet"):
        print(f"CTU 송신량 {key} (악성 라벨 대리 지표)", result[key]["volume_label_proxy"])
    print("분 단위 송신량 경보 비교", result["volume_alert_minutes"])
    print("패킷 시각 기준 집계 차이", result["timing_errors"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
