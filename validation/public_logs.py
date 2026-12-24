"""Local, pinned CTU and LANL projections. Labels never enter detector events."""

import gzip
import hashlib
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from ipaddress import IPv4Address, ip_address
from pathlib import Path

BASE = "ba371caee4c82c4e4b4983321c1f30612a3f0ea0"
FILES = {
    "pcap.zip": "fa1da03ac3797f70747c62b89f12cc31305cc260f74162c6b8060aeb2e74c518",
    "zeek.zip": "7350b5acfffbfd259266bf2f6ca1c3c7c721d80e59bc58502a8c82334a6f8065",
    "auth.part": "228030cb2e534ab9e3b7b50f0d0aa0cc16323aa10d7d0a6de06d2ff8859c0d25",
    "redteam.txt.gz": "606635837c684ad11e464075ecf97bc5df325ff7d7f64614d2d8c8af18051669",
}
RULES_HASH = "5624a2cc082d13c64a56cdd8449c360b1f791b4116238cb7ba2703822e374510"
CODE_HASH = "69b34e29586a3bf3b5bd51943c60772937d289044190b9126ea6e40ffdab9dce"
START, STOP = 213 * 3600, 214 * 3600
CAPTURES = ("benign-user-traffic-1", "malicious-malware-1", "malicious-malware-2",
            "malicious-portscan-1", "malicious-portscan-2", "malicious-portscan-3")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def verify_inputs(folder: Path, detector: Path):
    for name, expected in FILES.items():
        with (folder / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"{name} SHA-256 불일치")
    code = hashlib.sha256()
    for path in sorted(detector.glob("*.py")):
        code.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    rules = (detector / "rules.json").read_bytes().replace(b"\r\n", b"\n")
    if code.hexdigest() != CODE_HASH or hashlib.sha256(rules).hexdigest() != RULES_HASH:
        raise ValueError("기준 탐지 코드 또는 임계값 변경")


@dataclass
class Sample:
    events: list[dict] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    # In-memory only. Neither endpoints nor labels are included in the CLI file.
    connections: dict[str, tuple] = field(default_factory=dict)


def timestamp(micros: int) -> str:
    return (EPOCH + timedelta(microseconds=micros)).isoformat(timespec="microseconds")


def microseconds(value: str) -> int:
    scaled = Decimal(value) * 1_000_000
    if scaled < 0 or scaled != int(scaled):
        raise ValueError("Zeek 시각 정밀도 오류")
    return int(scaled)


def zeek_rows(lines, *, at_end: bool) -> Sample:
    sample = Sample()
    aliases = {}
    fields = []
    for line_no, raw in enumerate(lines, 1):
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("#fields\t"):
            fields = line.split("\t")[1:]
        if line.startswith("#"):
            continue
        if not line:
            sample.counts["blank"] += 1
            continue
        row = dict(zip(fields, line.split("\t"), strict=True))
        sample.counts["rows"] += 1
        state = row["conn_state"]
        if row["proto"] == "tcp" and state == "REJ":
            action = "deny"
        elif (row["proto"] in {"tcp", "udp"} and state in {"SF", "S1", "RSTO", "RSTR"}
              and int(row["resp_pkts"]) > 0):
            action = "allow"
            if row["duration"] == "-":
                sample.counts["missing_duration"] += 1
                continue
        else:
            sample.counts["no_reply" if state == "S0" else "other"] += 1
            continue
        stamp = microseconds(row["ts"])
        if action == "allow":
            end = stamp + microseconds(row["duration"])
            if stamp // 60_000_000 != end // 60_000_000:
                sample.counts["cross_minute"] += 1
            if at_end:
                stamp = end
        src = row["id.orig_h"]
        alias = aliases.setdefault(src, len(aliases) + 1)
        eid = f"z{line_no:07d}"
        if action == "allow":
            key = (ip_address(src).packed, ip_address(row["id.resp_h"]).packed,
                   int(row["id.orig_p"]), int(row["id.resp_p"]), 6 if row["proto"] == "tcp" else 17)
            sample.connections[eid] = key, microseconds(row["ts"]), int(row["orig_pkts"])
        sample.events.append({
            "type": "firewall", "time": timestamp(stamp), "id": eid, "device": f"d{alias}",
            "src_ip": str(IPv4Address(0x0A000000 + alias)), "dst_port": int(row["id.resp_p"]),
            "action": action, "bytes_sent": int(row["orig_ip_bytes"]),
        })
        sample.labels[eid] = row["label"]
        sample.counts[action] += 1
    return sample


def captures(folder: Path, *, at_end: bool):
    with zipfile.ZipFile(folder / "zeek.zip") as archive:
        for name in CAPTURES:
            # Never extract archive paths or join hosts across captures.
            with archive.open(f"zeek/ctu-idseval-6-{name}.conn-labeled.log") as stream:
                yield name, zeek_rows(stream, at_end=at_end)


def lanl_rows(lines, redteam) -> Sample:
    positives = {tuple(row.rstrip().split(b",")) for row in redteam
                 if START <= int(row.split(b",", 1)[0]) < STOP}
    matched = set()
    sample = Sample()
    sample.counts["positive_keys"] = len(positives)
    aliases = {}
    # The byte range cuts records at the edges. Both guards are outside the window.
    next(lines)
    first = last = None
    for line_no, line in enumerate(lines, 2):
        if not line.endswith(b"\n"):
            break
        stamp, src, account, origin, dest, _, _, orientation, result = line.rstrip().split(b",")
        sec = int(stamp)
        if last is not None and sec < last:
            raise ValueError("LANL 시각 순서 오류")
        if first is None:
            first = sec
        last = sec
        if not START - 60 <= sec < STOP:
            continue
        sample.counts["rows"] += 1
        if orientation != b"LogOn" or not re.fullmatch(rb"U\d+@[^?]+", account):
            sample.counts["outside_profile"] += 1
            continue
        outcome = {b"Fail": "failure", b"Success": "success"}[result]
        eid = f"a{line_no:08d}"
        alias = aliases.setdefault(account, len(aliases) + 1)
        sample.events.append({"id": eid, "time": timestamp(sec * 1_000_000), "type": "auth",
                              "account": f"u{alias}", "result": outcome})
        if sec < START:
            sample.counts["warmup"] += 1
        elif outcome == "failure":
            sample.counts["failures"] += 1
        else:
            sample.counts["successes"] += 1
            key = (stamp, account, origin, dest)
            if src == account and key in positives:
                # A key identifying two successes is ambiguous for event scoring.
                if key in matched:
                    raise ValueError("한 레드팀 키에 성공 이벤트가 여러 개입니다")
                matched.add(key)
                sample.labels[eid] = "positive"
            else:
                sample.labels[eid] = "unknown"
    if first is None or first >= START - 60 or last < STOP:
        raise ValueError("LANL 표본이 준비 구간 또는 평가 시각을 포함하지 않습니다")
    sample.counts.update(matched_keys=len(matched), unmatched_keys=len(positives - matched))
    return sample


def authentication(folder: Path) -> Sample:
    with (folder / "auth.part").open("rb") as rows, gzip.open(folder / "redteam.txt.gz") as labels:
        return lanl_rows(rows, labels)
