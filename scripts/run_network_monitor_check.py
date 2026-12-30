"""Run the desktop monitor in a temporary folder with synthetic logs, and measure what it costs.

Local interface counters are the real counters of this PC. Every log line and device is synthetic.
Only the loopback port given here is used, and the installed application's data is never opened.
"""
import argparse
import ctypes as c
import json
import os
import platform
import random
import secrets
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
HOST, PORT = "127.0.0.1", 8876
KEY = "SECURITYLAB_CHECK_KEY"
NET = "/api/offline-logs/network"
DEVICES = [("desk-01", 11, "PC"), ("desk-02", 12, "PC"), ("nas-01", 20, "NAS"), ("printer-01", 30, "Printer"),
           ("app-server", 40, "Server"), ("db-server", 41, "Server")]
# Shared address space: never routed on the Internet and never contacted here.
PEERS = ("100.64.10.5", "100.64.10.9", "100.64.20.2")


def ip(number):
    return f"192.168.50.{number}"


def mac(number):
    return f"02:00:00:00:50:{number:02x}"


class Logs:
    """Append-only synthetic writer that also rotates, like the devices that produce such logs."""

    def __init__(self, folder, seed=50):
        self.folder, self.random, self.rotated = folder, random.Random(seed), 0
        self.written = self.damaged = 0
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "inventory.csv").write_text("Host Name,IP Address,MAC Address,Device Type,Group\n" + "".join(
            f"{name},{ip(n)},{mac(n)},{kind},{'서버실' if n >= 40 else '사무실'}\n" for name, n, kind in DEVICES), "utf-8")

    def append(self, name, rows):
        with open(self.folder / name, "a", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                stream.write((row if isinstance(row, str) else json.dumps(row)) + "\n")

    def flow(self, at, source=None, scale=1):
        source = source or self.random.choice(DEVICES)[1]
        inside = self.random.random() < .5
        target = ip(self.random.choice([n for _, n, _ in DEVICES if n != source])) if inside else self.random.choice(PEERS)
        return {"ts": round(at, 6), "uid": "C" + secrets.token_hex(8), "id.orig_h": ip(source), "id.orig_p": self.random.randint(49152, 65000),
                "id.resp_h": target, "id.resp_p": 445 if inside else 443, "proto": "tcp" if self.random.random() < .85 else "udp",
                "orig_bytes": self.random.randint(500, 60_000) * scale, "resp_bytes": self.random.randint(900, 250_000), "conn_state": "SF"}

    def auth(self, at, account, result):
        return {"id": secrets.token_hex(8), "time": datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z"),
                "type": "auth", "account": account, "result": result}

    def history(self, hours=26, every=60):
        now = time.time()
        self.append("conn.log", (self.flow(now - s) for s in range(hours * 3600, 0, -every)))
        self.append("auth.jsonl", (self.auth(now - s, "analyst", "success") for s in range(hours * 3600, 0, -3600)))

    def tick(self, count):
        """One burst of rows. About 1 in 200 is damaged on purpose."""
        now, rows = time.time(), []
        for i in range(count):
            if self.random.random() < .005:
                rows.append('{"ts": 1, "id.orig_h": "192.168.')
                self.damaged += 1
            else:
                rows.append(self.flow(now - (count - i) / 1000))
        self.append("conn.log", rows)
        self.written += count

    def rotate(self):
        self.rotated += 1
        (self.folder / "conn.log").rename(self.folder / f"conn.{self.rotated}.log")
        self.append("conn.log", [])

    def new_device(self, number=77):
        now = time.time()
        self.append("dhcp.log", [{"ts": now, "uids": [], "mac": mac(number), "assigned_addr": ip(number), "host_name": "unknown-tablet"}])
        self.append("conn.log", [self.flow(now + i / 100, number) for i in range(12)])
        self.written += 12

    def failures(self, account="operator-a", count=8):
        now = time.time()
        self.append("auth.jsonl", [self.auth(now - (count - i), account, "failure") for i in range(count)])


class Usage:
    """CPU time, resident memory and handles of one process, read from Windows."""

    def __init__(self, pid):
        from controller.network.osinfo import Memory
        self.kernel, self.Memory = c.WinDLL("kernel32"), Memory
        self.kernel.OpenProcess.restype = c.c_void_p
        self.handle = c.c_void_p(self.kernel.OpenProcess(0x1000, False, pid))
        if not self.handle.value:
            raise SystemExit("서버 프로세스를 측정할 수 없습니다.")

    def read(self):
        times = [c.c_ulonglong() for _ in range(4)]
        info, handles = self.Memory(size=c.sizeof(self.Memory)), c.c_ulong()
        if not self.kernel.GetProcessTimes(self.handle, *map(c.byref, times)):
            raise OSError("GetProcessTimes")
        self.kernel.K32GetProcessMemoryInfo(self.handle, c.byref(info), info.size)
        self.kernel.GetProcessHandleCount(self.handle, c.byref(handles))
        return dict(cpu=(times[2].value + times[3].value) / 1e7, rss=info.rss, handles=handles.value)


class Server:
    """The real desktop application on another port, with its own temporary data."""

    def __init__(self, data, port):
        self.data, self.port, self.key, self.renewed = data, port, secrets.token_hex(16), 0
        self.start()

    def login(self):
        self.client.headers["X-CSRF-Token"] = self.client.post("/api/session", json={"access_token": self.key}).raise_for_status().json()["csrf_token"]

    def start(self):
        mark = self.data / "pid"
        mark.unlink(missing_ok=True)
        self.process = subprocess.Popen([sys.executable, "-m", "scripts.run_network_monitor_check", "--child", str(self.data), "--port", str(self.port)],
                                        cwd=ROOT, env={**os.environ, KEY: self.key}, stdin=subprocess.DEVNULL)
        self.client = httpx.Client(base_url=f"http://{HOST}:{self.port}", trust_env=False, timeout=30, headers={"origin": f"http://{HOST}:{self.port}"})
        for _ in range(150):
            if self.process.poll() is not None:
                raise SystemExit("임시 서버를 시작하지 못했습니다. 포트가 사용 중인지 확인하세요.")
            try:
                self.login()
                break
            except httpx.TransportError:
                time.sleep(.2)
        else:
            raise SystemExit("임시 서버가 응답하지 않습니다.")
        self.usage = Usage(int(mark.read_text()))

    def get(self, path):
        response = self.client.get(NET + path)
        if response.status_code == 401:
            # A session ends after an hour. Collection goes on, and the person signs in again.
            self.renewed += 1
            self.login()
            response = self.client.get(NET + path)
        return response.raise_for_status().json()

    def post(self, path, body):
        return self.client.post(NET + path, json=body).raise_for_status().json()

    def stop(self):
        """An abrupt end, as after a crash or power loss."""
        self.client.close()
        self.process.kill()
        self.process.wait(30)

    def size(self):
        return sum(p.stat().st_size for p in (self.data / "app").glob("history.sqlite3*"))


def child(data, port):
    import uvicorn
    from scripts.serve_offline_logs import KEEP_ALIVE, offline_app
    app = offline_app(data / "app", os.environ.pop(KEY), port=port)
    (data / "pid").write_text(str(os.getpid()))
    uvicorn.run(app, host=HOST, port=port, proxy_headers=False, access_log=False, log_level="warning", timeout_keep_alive=KEEP_ALIVE)


def register(server, folder):
    text = (folder / "inventory.csv").read_text("utf-8")
    body = dict(name="합성 장비 목록", format="csv", text=text, nature="synthetic", managed=True)
    server.post("/import/commit", dict(body, digest=server.post("/import/preview", body)["digest"]))
    for name, pattern, kind in (("합성 연결 로그", "conn*.log", "zeek"), ("합성 주소 할당 로그", "dhcp.log", "zeek"), ("합성 인증 기록", "auth.jsonl", "securitylab")):
        server.post("/sources", dict(name=name, folder=str(folder), pattern=pattern, kind=kind, nature="synthetic", from_start=True, silent_minutes=60, start=True))


def settled(server, expected, seconds=120):
    """Wait for every complete row, then return what was stored, excluded and seen twice."""
    for _ in range(seconds):
        row = next(s for s in server.get("/sources")["items"] if s["pattern"] == "conn*.log")
        found = row["events"] + row["excluded"] + row["duplicates"]
        if found >= expected:
            break
        time.sleep(1)
    return dict(expected=expected, stored=row["events"], excluded=row["excluded"], duplicates=row["duplicates"], missing=expected - found)


def summary(samples, waits, passes=()):
    first, last = samples[0], samples[-1]
    seconds = last["at"] - first["at"]
    one = 100 * (last["cpu"] - first["cpu"]) / seconds
    steps = [100 * (b["cpu"] - a["cpu"]) / (b["at"] - a["at"]) / os.cpu_count() for a, b in zip(samples, samples[1:])]
    out = dict(minutes=round(seconds / 60, 2), cpu_percent_of_pc=round(one / os.cpu_count(), 3), cpu_percent_of_one_core=round(one, 2),
               cpu_peak_interval_percent_of_pc=round(max(steps), 2), rss_start_mb=round(first["rss"] / 2**20, 1), rss_end_mb=round(last["rss"] / 2**20, 1),
               rss_peak_mb=round(max(s["rss"] for s in samples) / 2**20, 1), handles_start=first["handles"], handles_end=last["handles"],
               database_mb=round(last["db"] / 2**20, 2))
    if waits:
        out["overview_ms"] = dict(median=round(statistics.median(waits), 1), p95=round(sorted(waits)[int(len(waits) * .95)], 1), max=round(max(waits), 1))
    if passes:
        # One entry per finished collection pass, as the application itself reports it.
        ends = sorted({p["last_pass_at"] for p in passes if p["last_pass_at"]})
        gaps = [b - a for a, b in zip(ends, ends[1:])]
        times = [p["pass_ms"] for p in passes]
        out["collection"] = dict(pass_ms=dict(median=round(statistics.median(times), 1), max=round(max(times), 1)),
                                 seconds_between_passes=dict(median=round(statistics.median(gaps), 2), max=round(max(gaps), 2)) if gaps else None,
                                 thread_running=all(p["running"] for p in passes), failed_passes_seen=sum(p["failures"] > 0 for p in passes))
    return out


def outage(server, logs, rate, seconds):
    """Hold a real write lock on the application's database from here, across at least one minute boundary."""
    path = server.data / "app" / "history.sqlite3"
    lock = sqlite3.connect(path, isolation_level=None, timeout=30)
    seen, waits = [], []
    lock.execute("BEGIN IMMEDIATE")
    begin = time.time()
    try:
        while time.time() - begin < seconds:
            logs.tick(rate * 5)
            time.sleep(5)
            start = time.perf_counter()
            seen.append(server.get("/overview")["health"])
            waits.append((time.perf_counter() - start) * 1000)
    finally:
        lock.execute("ROLLBACK")
        end = time.time()
    # One more full minute, so the last locked minute is complete and saved.
    time.sleep(75)
    first, last = int(begin) // 60 * 60, int(end) // 60 * 60
    saved = lock.execute("SELECT minute, max(seconds) FROM net_traffic WHERE minute BETWEEN ? AND ? GROUP BY minute ORDER BY minute",
                         (first, last)).fetchall()
    lock.close()
    after = server.get("/overview")["health"]
    return dict(locked_seconds=round(end - begin), failed_passes_seen=sum(h["failures"] > 0 for h in seen),
                unsaved_minutes_peak=max(h["unsaved_minutes"] for h in seen), overview_ms_max=round(max(waits), 1),
                thread_running=all(h["running"] for h in [*seen, after]), minutes_expected=(last - first) // 60 + 1,
                measured_seconds_per_minute=[round(row[1], 1) for row in saved],
                failures_after=after["failures"], unsaved_minutes_after=after["unsaved_minutes"])


def observe(server, seconds, *, logs=None, rate=0, ui=False, marks=(), rotate=600):
    """Sample every five seconds on an absolute clock. `marks` are extra cumulative summaries, in minutes."""
    samples, waits, passes, found = [], [], [], {}
    begin, turned = time.monotonic(), time.monotonic()
    marks = sorted(marks)
    for step in range(int(seconds // 5) + 1):
        time.sleep(max(0, begin + step * 5 - time.monotonic()))
        samples.append(dict(server.usage.read(), at=time.monotonic(), db=server.size()))
        if ui:
            start = time.perf_counter()
            passes.append(server.get("/overview")["health"])
            waits.append((time.perf_counter() - start) * 1000)
        if logs:
            logs.tick(rate * 5)
            if time.monotonic() - turned >= rotate:
                turned = time.monotonic()
                logs.rotate()
        while marks and samples[-1]["at"] - begin >= marks[0] * 60:
            found[f"{marks.pop(0)}m"] = summary(samples, waits, passes)
            print("측정", list(found)[-1], json.dumps(list(found.values())[-1]), flush=True)
    return found or {"all": summary(samples, waits, passes)}, len(waits)


def measure(args):
    with tempfile.TemporaryDirectory(prefix="securitylab-monitor-", dir=args.directory, ignore_cleanup_errors=True) as temporary:
        data = Path(temporary)
        logs = Logs(data / "logs")
        server = Server(data, args.port)
        try:
            time.sleep(10)
            idle, _ = observe(server, args.idle * 60)
            logs.history()
            before = sum(1 for _ in open(logs.folder / "conn.log", encoding="utf-8"))
            register(server, logs.folder)
            settled(server, before)
            marks = [m for m in (5, 30, 60) if m <= args.minutes] or [args.minutes]
            active, refreshes = observe(server, args.minutes * 60, logs=logs, rate=args.rate, ui=True, marks=marks)
            broken = outage(server, logs, args.rate, args.outage) if args.outage else None
            logs.new_device()
            expected = before + logs.written
            steady = settled(server, expected)
            opened = server.get("/alerts?type=new_asset")["total"]
            server.stop()
            logs.tick(500)
            logs.rotate()
            logs.tick(500)
            server.start()
            restart = settled(server, expected + 1000)
            health = server.get("/overview")["health"]
        finally:
            server.stop()
        report = dict(
            generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
            machine=dict(cpu=platform.processor(), logical_cpus=os.cpu_count(), system=platform.platform(), python=platform.python_version()),
            method="Separate server process, Windows process counters every 5 s. CPU is a share of all logical CPUs unless stated.",
            data="Interface counters: this PC. Logs, devices and alerts: synthetic.",
            workload=dict(rows_per_second=args.rate, overview_every_seconds=5, overview_requests=refreshes, rotations=logs.rotated, history_rows=before, damaged_rows=logs.damaged, sessions_renewed=server.renewed),
            targets=dict(idle_cpu_percent_max=5, memory_mb_max=500, refresh_seconds=5),
            idle_without_logs_or_ui=idle, collecting_with_ui=active, database_locked=broken, rows_after_run=steady, rows_after_abrupt_restart=restart,
            new_device_alerts=opened, final_events=health["storage"]["events"], collector_failures=health["failures"])
        worst = max([*idle.values(), *active.values()], key=lambda r: r["rss_peak_mb"])["rss_peak_mb"]
        report["met"] = dict(idle_cpu=next(iter(idle.values()))["cpu_percent_of_pc"] <= 5, memory=worst <= 500,
                             nothing_lost_or_repeated=not any((steady["missing"], steady["duplicates"], restart["missing"], restart["duplicates"])))
        if broken:
            minutes = broken["measured_seconds_per_minute"]
            report["met"]["recovered_after_lock"] = bool(
                broken["unsaved_minutes_peak"] and broken["thread_running"] and not broken["failures_after"] and not broken["unsaved_minutes_after"]
                and len(minutes) == broken["minutes_expected"] and all(45 <= value <= 75 for value in minutes))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", "utf-8")
    print(text, flush=True)
    return 0 if all(report["met"].values()) else 1


def serve(args):
    """A browsable copy. The access key is written to the chosen folder only."""
    if not args.directory:
        raise SystemExit("--serve에는 --directory가 필요합니다.")
    args.directory.mkdir(parents=True, exist_ok=True)
    data = args.directory.resolve()
    logs = Logs(data / "logs")
    if not (logs.folder / "conn.log").exists():
        logs.history()
    server = Server(data, args.port)
    (data / "access.txt").write_text(server.key, "ascii")
    print(f"http://{HOST}:{args.port}/ · 접근 키는 {data / 'access.txt'} · 합성 로그 {logs.folder}", flush=True)
    started = time.monotonic()
    appeared = False
    try:
        while server.process.poll() is None:
            logs.tick(args.rate)
            if not appeared and args.new_device and time.monotonic() - started > args.new_device:
                appeared = True
                logs.new_device()
                logs.failures()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=5, help="수집 측정 시간 (5, 30, 60분 지점의 누적값을 기록)")
    parser.add_argument("--idle", type=float, default=2, help="로그와 화면 없이 측정하는 시간(분)")
    parser.add_argument("--outage", type=float, default=0, help="측정 뒤 DB를 실제로 잠가 저장을 막는 시간(초)")
    parser.add_argument("--rate", type=int, default=5, help="초당 합성 로그 행")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--directory", type=Path, help="임시 자료를 둘 폴더")
    parser.add_argument("--output", type=Path, help="측정 결과 JSON")
    parser.add_argument("--serve", action="store_true", help="브라우저로 확인할 임시 실행본")
    parser.add_argument("--new-device", type=float, default=0, help="--serve에서 새 장비가 나타날 때까지의 초")
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("Windows에서만 측정할 수 있습니다.")
    if args.child:
        return child(args.child, args.port)
    return serve(args) if args.serve else measure(args)


if __name__ == "__main__":
    raise SystemExit(main())
