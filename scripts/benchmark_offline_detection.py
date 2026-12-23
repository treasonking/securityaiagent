"""Deterministic offline CLI load test, using a fresh Python process for each run."""

import argparse
import hashlib
import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
from array import array
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def row_numbers(minutes, order):
    rng = random.Random(719)
    if order == "shuffled":
        indices = array("I", range(minutes * 1000))
        rng.shuffle(indices)
        yield from indices
        return
    for minute in range(minutes):
        indices = list(range(minute * 1000, (minute + 1) * 1000))
        if order == "minute":
            rng.shuffle(indices)
        yield from indices


def concentration_size(minutes):
    """Reserve four full baseline minutes, then up to 100k rows per rule."""
    if minutes < 7:
        raise ValueError("Concentrated runs require at least 7000 rows")
    return min(100, (minutes - 4) // 3) * 1000


def concentrated_row(position, size, prefix):
    kind, index = divmod(position, size)
    last = index == size - 1
    stamp = prefix + (":01.000Z" if last else ":00.000Z")
    if kind == 2:
        return dict(type="auth", time=stamp, account="employee-0", id=f"hot-f{index:06}",
                    result="success" if last else "failure")
    flow = dict(type="firewall", time=stamp, device="station-0", src_ip="198.51.100.1")
    if kind == 0:
        return dict(flow, id=f"hot-p{index:06}", action="deny", bytes_sent=0,
                    dst_port=3000 if last else 1000 + index % 2)
    return dict(flow, id=f"hot-v{index:06}", action="allow", dst_port=9000, bytes_sent=40)


def generate(path, minutes, order="minute", profile="distributed"):
    """Generate distributed incidents or one dense burst on a single host and account."""
    start = datetime(2024, 2, 28, 23)
    prefixes = [(start + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M") for m in range(minutes)]
    size = concentration_size(minutes) if profile == "concentrated" else 0
    cutoff = minutes * 1000 - 3 * size
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for number in row_numbers(minutes, order):
            if number >= cutoff:
                row = concentrated_row(number - cutoff, size, prefixes[cutoff // 1000])
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                continue
            minute, position = divmod(number, 1000)
            i, kind = divmod(position, 4)
            burst = not size and minute % 10 == 9
            tag = f"{minute}-{i}"
            host = 0 if size else i % 50
            stamp = f"{prefixes[minute]}:{i // 10:02}.{i % 10}"
            if kind < 2:
                flow = dict(type="firewall", time=stamp + "00Z", device=f"station-{host}",
                            src_ip=f"198.51.100.{host + 1}")
                if kind == 0:
                    port = 3000 if burst and i == 100 else 1000 + (i // 50) % 2
                    row = dict(flow, id=f"p{tag}", dst_port=port, action="deny", bytes_sent=0)
                else:
                    sent = 160 if burst and host == 1 else 40
                    row = dict(flow, id=f"v{tag}", dst_port=9000, action="allow", bytes_sent=sent)
            else:
                user = "special" if burst and i < 2 else f"employee-{host}"
                if kind == 2:
                    row = dict(type="auth", time=stamp + "01Z", account=user, id=f"f{tag}", result="failure")
                else:
                    row = dict(type="auth", time=stamp + "02Z", account=user, id=f"s{tag}",
                               result="failure" if burst and i == 0 else "success")
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")


def expected_alerts(minutes, profile="distributed"):
    if profile == "concentrated":
        size = concentration_size(minutes)
        cutoff = minutes - 3 * size // 1000
        baseline = [f"v{m}-{i}" for m in range(cutoff - 4, cutoff) for i in range(250)]
        return [
            ("denied_ports", [f"hot-p{i:06}" for i in range(size)]),
            ("login_after_failures", [f"hot-f{i:06}" for i in range(size)]),
            ("outbound_spike", baseline + [f"hot-v{i:06}" for i in range(size)]),
        ]
    expected = []
    for minute in range(9, minutes, 10):
        expected.append(("denied_ports", [f"p{minute}-{i}" for i in (0, 50, 100)]))
        expected.append(("login_after_failures", [f"{kind}{minute}-{i}" for i in (0, 1) for kind in "fs"]))
        expected.append(("outbound_spike", [
            f"v{m}-{i}" for m in range(minute - 4, minute + 1) for i in range(1, 250, 50)
        ]))
    return sorted(expected)


def peak_bytes():
    """Read the analyzer's high-water mark, not the Windows venv launcher process."""
    if sys.platform != "win32":
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss if sys.platform == "darwin" else rss * 1024

    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
            ("peak_working_set", ctypes.c_size_t), ("remaining", ctypes.c_size_t * 7),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    get_memory = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    counters = Counters()
    if not get_memory(kernel.GetCurrentProcess(), ctypes.byref(counters), ctypes.sizeof(counters)):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_working_set


# Run the real CLI entry point. Print peak memory only after the report has been saved.
RUNNER = """
import runpy
try:
    runpy.run_module('offline_detection', run_name='__main__')
finally:
    from scripts.benchmark_offline_detection import peak_bytes
    print(peak_bytes())
"""


def benchmark(folder, rows, repeats, order="minute", profile="distributed"):
    source = folder / "load.jsonl"
    output = folder / "result.json"
    generate(source, rows // 1000, order, profile)
    return measure(source, output, rows, repeats, order, profile)


def measure(source, output, rows, repeats, order, profile):
    with source.open("rb") as stream:
        input_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    expected = expected_alerts(rows // 1000, profile)
    seconds, peaks = [], []
    digest = None
    for _ in range(repeats):
        output.unlink(missing_ok=True)
        start = time.perf_counter()
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-S", "-c", RUNNER, "--input", source, "--output", output],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        )
        elapsed = time.perf_counter() - start
        if result.returncode:
            raise RuntimeError(result.stderr[:500])
        peak = int(result.stdout.splitlines()[-1])
        raw = output.read_bytes()
        report = json.loads(raw)
        actual = sorted((item["rule_id"], item["event_ids"]) for item in report["alerts"])
        if actual != expected or report["summary"]["accepted"] != rows or report["errors"]:
            raise RuntimeError("Load test failed the row count or alert evidence check")
        concentrated = profile == "concentrated"
        expected_holds = 3 if concentrated else 50 * min(3, rows // 1000)
        if len(report["deferred"]) != expected_holds or report["summary"]["alerts"] != len(expected):
            raise RuntimeError("Unexpected warm-up or alert count")
        current_size = concentration_size(rows // 1000) if concentrated else 5
        for alert in report["alerts"]:
            if (alert["rule_id"] == "outbound_spike" and
                    alert["observed"]["current_event_ids"] != alert["event_ids"][-current_size:]):
                raise RuntimeError("Current bucket evidence changed")
        current = hashlib.sha256(raw).hexdigest()
        if digest and digest != current:
            raise RuntimeError("Repeated reports differ")
        digest = current
        seconds.append(round(elapsed, 3))
        peaks.append(round(peak / 2**20, 2))
    return dict(rows=rows, order=order, profile=profile, input_sha256=input_digest,
                evidence_refs=sum(len(ids) for _, ids in actual),
                input_bytes=source.stat().st_size, seconds=seconds,
                median_seconds=statistics.median(seconds), peak_mib=peaks,
                report_sha256=digest, summary=report["summary"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", nargs="+", type=int, default=[100_000, 500_000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--orders", nargs="+", choices=("minute", "ordered", "shuffled"), default=["minute"])
    parser.add_argument("--profile", choices=("distributed", "concentrated"), default="distributed")
    args = parser.parse_args()
    if args.repeats < 1 or any(n < 1000 or n % 1000 for n in args.rows):
        parser.error("Use positive multiples of 1000 rows and at least one repetition")
    if args.profile == "concentrated" and min(args.rows) < 7000:
        parser.error("Concentrated runs require at least 7000 rows")
    with tempfile.TemporaryDirectory() as tmp:
        for rows in args.rows:
            reference = None
            for order in args.orders:
                result = benchmark(Path(tmp), rows, args.repeats, order, args.profile)
                if reference is not None and result["report_sha256"] != reference:
                    raise RuntimeError("Changing input order changed the report")
                reference = result["report_sha256"]
                print(json.dumps(result), flush=True)
