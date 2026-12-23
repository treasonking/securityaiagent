"""Stress the offline CLI with one timestamp and one subject per input."""

import argparse
import filecmp
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .benchmark_offline_detection import ROOT, RUNNER, row_numbers


CASES = ("ports", "login", "outbound")
STAMP = "2026-01-01T00:00:00.000000Z"
INTERVAL = 0.05


def generate(source: Path, case: str, rows: int, order: str):
    """Use fixed-width IDs so numeric and lexical ties break the same way."""
    common = dict(time=STAMP, id=case + "-%08d")
    flow = dict(common, type="firewall", device="single", src_ip="192.0.2.7")

    def template(**fields):
        return (json.dumps(fields, separators=(",", ":")) + "\n").encode("ascii")

    if case == "ports":
        def denial(port):
            return template(**flow, action="deny", dst_port=port, bytes_sent=0)
        even, odd, last = denial(80), denial(443), denial(8443)
    elif case == "login":
        login = dict(common, type="auth", account="single")
        even = odd = template(**login, result="failure")
        last = template(**login, result="success")
    elif case == "outbound":
        even = odd = last = template(**flow, action="allow", dst_port=443, bytes_sent=40)
    else:
        raise ValueError("unknown case")

    with source.open("wb", buffering=1024 * 1024) as stream:
        for i in row_numbers(rows // 1000, order):
            pattern = last if i == rows - 1 else (odd if i % 2 else even)
            stream.write(pattern % i)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path: Path, case: str, rows: int) -> dict:
    """Check every ID in order. Never materialize a multi-million-element array."""
    metadata = bytearray()
    checked = {}
    with path.open("rb") as stream:
        for line in stream:
            metadata.extend(line)
            key = line.strip()
            if key not in (b'"event_ids": [', b'"current_event_ids": ['):
                if len(metadata) > 64 * 1024:
                    raise ValueError("Unexpected report structure")
                continue
            field = key.split(b'"')[1].decode("ascii")
            if field in checked:
                raise ValueError(f"Unexpected second {field} array")
            pattern = b'"' + case.encode("ascii") + b'-%08d",'
            for i in range(rows):
                expected = pattern % i
                if i == rows - 1:
                    expected = expected[:-1]
                if stream.readline().strip() != expected:
                    raise ValueError(f"{field} mismatch at index {i}")
            closing = stream.readline()
            if closing.strip() not in (b"]", b"],"):
                raise ValueError(f"Unexpected end of {field}")
            metadata.extend(closing)
            checked[field] = rows

    report = json.loads(metadata)
    alerts = int(case == "ports")
    holds = int(case == "outbound")
    expected = dict(accepted=rows, total_lines=rows, excluded=0, alerts=alerts, deferred=holds,
                    alerts_by_rule=dict(denied_ports=alerts, login_after_failures=0, outbound_spike=0))
    if (report["summary"] != expected or report["errors"] or
            len(report["alerts"]) != alerts or len(report["deferred"]) != holds):
        raise ValueError("Unexpected counts for simultaneous events")

    expected_ids = {}
    if case != "login":
        expected_ids["event_ids"] = rows
        item, = report["alerts"] + report["deferred"]
        if item["start"] != STAMP or item["end"] != STAMP:
            raise ValueError("Unexpected evidence time")
        if case == "ports":
            observed = dict(src_ip="192.0.2.7", denials=rows, distinct_ports=3, ports=[80, 443, 8443])
            if item["rule_id"] != "denied_ports" or item["observed"] != observed:
                raise ValueError("Expected one threshold crossing at the last ID")
        else:
            expected_ids["current_event_ids"] = rows
            # The two ID arrays have already been checked and stripped above.
            observed = dict(device="single", current_bytes=40 * rows, baseline_samples=0,
                            baseline_bytes=[], current_first_at=STAMP, current_last_at=STAMP,
                            current_event_ids=[], mean_bytes=None, threshold_bytes=None)
            if (item["rule_id"] != "outbound_spike" or item["observed"] != observed or
                    item["reason"] != "판정 보류 · 기준선 표본 부족"):
                raise ValueError("Expected a single bucket with no baseline")
    if checked != expected_ids:
        raise ValueError("Missing or unexpected evidence array")
    return dict(summary=report["summary"], checked_ids=checked, report_sha256=sha256(path))


def sample_disk(scratch: Path, output_dir: Path, pid: int) -> tuple[int, int]:
    """Logical sizes of live SQLite files and of the unpublished CLI output."""
    database = staging = 0
    # Unix SQLite typically unlinks temp files immediately. Count open files
    # under the private directory via procfs, including deleted sort files.
    if sys.platform.startswith("linux"):
        handles = Path(f"/proc/{pid}/fd")
        try:
            files = list(handles.iterdir())
        except FileNotFoundError:
            files = []
    else:
        files = list(scratch.iterdir())
    for path in files:
        try:
            if sys.platform.startswith("linux") and not os.readlink(path).startswith(str(scratch) + "/"):
                continue
            database += path.stat().st_size
        except FileNotFoundError:
            continue  # The sorter can close between enumeration and stat.
    for path in output_dir.glob(".offline-*.tmp"):
        try:
            staging += path.stat().st_size
        except FileNotFoundError:
            continue
    return database, staging


def measure(source: Path, output: Path, scratch: Path) -> dict:
    env = dict(os.environ, TMP=str(scratch), TEMP=str(scratch),
               TMPDIR=str(scratch), SQLITE_TMPDIR=str(scratch))
    command = [sys.executable, "-X", "utf8", "-S", "-c", RUNNER,
               "--input", source, "--output", output]
    peak_db = peak_stage = peak_total = samples = 0
    with tempfile.TemporaryFile() as errors:
        start = time.perf_counter()
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=errors) as child:
            while child.poll() is None:
                database, staging = sample_disk(scratch, output.parent, child.pid)
                peak_db = max(peak_db, database)
                peak_stage = max(peak_stage, staging)
                peak_total = max(peak_total, database + staging)
                samples += 1
                try:
                    child.wait(timeout=INTERVAL)
                except subprocess.TimeoutExpired:
                    pass
            stdout, _ = child.communicate()
        elapsed = time.perf_counter() - start
        if child.returncode:
            errors.seek(0)
            raise RuntimeError(errors.read(500).decode("utf8", errors="replace"))
    if any(scratch.iterdir()) or list(output.parent.glob(".offline-*.tmp")):
        raise RuntimeError("Temporary files survived CLI exit")
    return dict(seconds=round(elapsed, 3), peak_memory_bytes=int(stdout.splitlines()[-1]),
                peak_sqlite_bytes=peak_db, peak_staging_bytes=peak_stage,
                peak_temp_bytes=peak_total, samples=samples, report_bytes=output.stat().st_size)


def run(case: str, rows: int) -> dict:
    if not 1000 <= rows <= 100_000_000 or rows % 1000:
        raise ValueError("Use 1,000 to 100,000,000 rows in multiples of 1,000")
    if sys.platform != "win32" and not sys.platform.startswith("linux"):
        raise RuntimeError("Disk monitoring requires Windows or Linux with procfs")
    results = {}
    with tempfile.TemporaryDirectory(prefix="same-time-") as folder:
        base = Path(folder).resolve()
        source = base / "events.jsonl"
        scratch = base / "sqlite"
        scratch.mkdir()
        for order in ("ordered", "shuffled"):
            output = base / (order + ".json")
            generate(source, case, rows, order)
            print(f"{case} {order}: generated {rows:,} rows", file=sys.stderr, flush=True)
            stats = measure(source, output, scratch)
            if rows >= 1_000_000 and not stats["peak_sqlite_bytes"]:
                raise RuntimeError("No SQLite temporary storage observed")
            stats.update(input_bytes=source.stat().st_size, input_sha256=sha256(source))
            stats.update(verify(output, case, rows))
            results[order] = stats
            print(f"{case} {order}: verified {json.dumps(stats)}", file=sys.stderr, flush=True)
        if results["ordered"]["input_sha256"] == results["shuffled"]["input_sha256"]:
            raise RuntimeError("Input permutation did not change")
        if not filecmp.cmp(base / "ordered.json", base / "shuffled.json", shallow=False):
            raise RuntimeError("Input order changed the CLI report")
    return dict(case=case, rows=rows, timestamp=STAMP, shuffle_seed=719,
                sample_interval_seconds=INTERVAL, identical_report_bytes=True, results=results,
                python=sys.version.split()[0], platform=sys.platform, sqlite=sqlite3.sqlite_version)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--rows", type=int, default=10_000_000)
    args = parser.parse_args()
    print(json.dumps(run(args.case, args.rows), indent=2))
