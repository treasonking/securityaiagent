"""Score the 30 frozen, synthetic cases against a real local CLI report."""

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from ipaddress import ip_address
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "validation/offline_detection"
INPUT = FIXTURES / "events.jsonl"
LABELS = FIXTURES / "expectations.json"
CONFIG = ROOT / "offline_detection/rules.json"
REFERENCE = "eb30a1fbbc52ab59d80d742e5b4ba44b97b5083a"
FROZEN = "9ba08f1e8dc3743c9d00ece716d9f0404f298030"
PINNED = {
    INPUT: "3419c9b896262fd03ac5a37c678c4e8d7b6a784334c1e4b19c34f7e5152ae671",
    LABELS: "dad862834408dedefc5a4604ee03526c33676c6a015bf4e13b2d2fb7a032cb4f",
    CONFIG: "5624a2cc082d13c64a56cdd8449c360b1f791b4116238cb7ba2703822e374510",
}
SUBJECT = {"denied_ports": "src_ip", "login_after_failures": "account", "outbound_spike": "device"}
LABEL = {"alert": "경보", "normal": "정상", "deferred": "보류"}
BINARY = {("alert", "alert"): "tp", ("alert", "normal"): "fn",
          ("normal", "alert"): "fp", ("normal", "normal"): "tn"}


def digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def ratio(numerator, denominator):
    return f"{numerator / denominator:.1%}" if denominator else "산출 불가"


def metrics(rows):
    counts = Counter(BINARY.get((r["expected"], r["actual"])) for r in rows)
    held = sum(r["expected"] == r["actual"] == "deferred" for r in rows)
    expected = sum(r["expected"] == "deferred" for r in rows)
    return {
        **{name: counts[name] for name in ("tp", "fp", "fn", "tn")},
        "hold_matches": held, "hold_expected": expected, "hold_mismatches": counts[None] - held,
        "precision": ratio(counts["tp"], counts["tp"] + counts["fp"]),
        "recall": ratio(counts["tp"], counts["tp"] + counts["fn"]),
        "hold_match_rate": ratio(held, expected),
    }


def compare(report, labels, events):
    if report["errors"] or report["summary"]["accepted"] != len(events):
        raise ValueError("입력 행이 누락되거나 제외되어 채점할 수 없습니다")
    by_id = {row["id"]: row for row in events}
    cases = {c["id"]: c for c in labels}
    if len(by_id) != len(events) or len(cases) != len(labels):
        raise ValueError("중복된 이벤트 또는 사례 ID")
    alerts = defaultdict(list)
    holds = defaultdict(list)
    for item in report["alerts"]:
        # Associate even a premature trigger with its case, then check the evidence.
        trigger = item["event_ids"][-1]
        if trigger not in by_id or trigger.split("-")[0] not in cases:
            raise ValueError("사례에 속하지 않는 경보가 있습니다")
        alerts[trigger.split("-")[0]].append(item)
    for item in report["deferred"]:
        for event_id in item["observed"]["current_event_ids"]:
            holds[event_id].append(item)

    results = []
    for case in labels:
        name, rule = case["id"], case["rule"]
        focus = case["focus"]
        # Only a hold on the designated observation counts. Earlier warm-up
        # buckets and background devices are not separate test cases.
        matches = alerts[name] + holds[focus]
        actual = "alert" if alerts[name] else "deferred" if holds[focus] else "normal"
        reasons = []
        if actual != case["expected"]:
            reasons.append({"alert": "예상하지 않은 경보 발생", "normal": "평가 시점에 경보·보류 없음",
                            "deferred": "평가 구간을 기준선 부족으로 보류"}[actual])
        if len(matches) > 1:
            reasons.append("한 사례에서 중복 또는 상충 판정")
        key = SUBJECT[rule]
        subject = by_id[focus][key]
        if key == "src_ip":
            subject = str(ip_address(subject))
        for item in matches:
            if item["rule_id"] != rule or item["observed"].get(key) != subject:
                reasons.append("규칙 또는 대상 불일치")
            if actual == case["expected"] and item["event_ids"] != case["evidence"]:
                reasons.append("근거 ID 또는 순서 불일치")
        results.append({**case, "actual": actual, "issues": reasons,
                        "actual_evidence": [m["event_ids"] for m in matches]})
    return results


def markdown(data):
    lines = [
        "# 오프라인 탐지기 독립 평가 30건", "",
        f"평가 기준 SHA {REFERENCE}", "", f"기대값 고정 커밋 {FROZEN}", "",
        "각 사례의 설명과 기대값은 탐지기를 실행하기 전에 별도 파일로 고정했다. "
        "기본 규칙을 알고 설계한 합성 시험이며 운영 환경의 정확도를 추정하지 않는다.", "",
        "## 사용한 기본 설정", "", "~~~json", json.dumps(data["config"], indent=2), "~~~", "",
        "## 사례별 판정 성적", "",
        "| 규칙 | TP | FP | FN | TN | 보류 일치/기대 | 보류 불일치 | 정밀도 | 재현율 | 보류 일치율 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in data["metrics"].items():
        lines.append(("| " + name + " | {tp} | {fp} | {fn} | {tn} | {hold_matches}/{hold_expected} | "
                      "{hold_mismatches} | {precision} | {recall} | {hold_match_rate} |").format(**m))
    s = data["summary"]
    lines.extend(["", f"CLI는 {s['accepted']}행을 분석하고 {s['excluded']}행을 제외했다. "
                  f"경보 {s['alerts']}건, 원본 보류 {s['deferred']}건이다. "
                  f"판정 또는 근거가 불일치한 사례는 {data['mismatches']}건이다.", "",
                  "한 사례당 한 번 채점한다. 송신량은 지정한 이벤트가 속한 현재 구간만 보류로 세며 "
                  "초기 수집 구간과 다른 장비의 보류는 제외한다. 기대·실제 중 하나라도 보류이면 "
                  "이진 혼동행렬에서 분리한다. 규칙·대상·근거 오류도 별도 불일치로 기록한다.", "",
                  "| 사례 | 평가 이벤트 | 기대 | 실제 | 사전 판단 근거 | 불일치 사유 |",
                  "|---|---|---|---|---|---|"])
    for row in data["cases"]:
        lines.append(f"| {row['id']} | {row['focus']} | {LABEL[row['expected']]} | "
                     f"{LABEL[row['actual']]} | {row['reason']} | {', '.join(row['issues']) or '없음'} |")
    lines.extend(["", "[실제 CLI 보고서](report.json) · [기대·실제 근거 및 파일 해시](evaluation.json)", ""])
    return "\n".join(lines)


def evaluate(output):
    for path, expected in PINNED.items():
        if digest(path) != expected:
            raise ValueError(f"고정한 파일이 변경되었습니다 ({path.name})")
    labels = json.loads(LABELS.read_bytes())
    events = [json.loads(line) for line in INPUT.read_bytes().splitlines()]
    output.mkdir(parents=True, exist_ok=False)
    report_path = output.resolve() / "report.json"
    subprocess.run([sys.executable, "-X", "utf8", "-S", "-m", "offline_detection",
                    "--input", INPUT, "--config", CONFIG, "--output", report_path], cwd=ROOT, check=True)
    report = json.loads(report_path.read_bytes())
    rows = compare(report, labels, events)
    files = [*PINNED, *sorted(CONFIG.parent.glob("*.py"))]
    result = {
        "reference_sha": REFERENCE, "fixture_commit": FROZEN,
        "sha256_lf": {p.relative_to(ROOT).as_posix(): digest(p) for p in files},
        "report_sha256_lf": digest(report_path), "config": json.loads(CONFIG.read_bytes()),
        "summary": report["summary"], "cases": rows,
        "metrics": {rule: metrics([r for r in rows if r["rule"] == rule]) for rule in SUBJECT},
        "mismatches": sum(bool(row["issues"]) for row in rows),
    }
    result["metrics"]["all"] = metrics(rows)
    (output / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf8", newline="\n")
    text = markdown(result)
    (output / "README.md").write_text(text, encoding="utf8", newline="\n")
    print(text.split("## 사례별 판정 성적")[1].split("| 사례 |")[0].strip())
    for row in rows:
        if row["issues"]:
            print(row["id"], "기대", LABEL[row["expected"]], "실제", LABEL[row["actual"]], *row["issues"])
    return int(bool(result["mismatches"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="새 결과 디렉터리")
    args = parser.parse_args()
    try:
        return evaluate(args.output_dir)
    except FileExistsError:
        parser.error("기존 결과를 보존합니다. 새 출력 디렉터리를 지정하세요")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
