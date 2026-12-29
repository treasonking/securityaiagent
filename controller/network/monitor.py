"""One background thread: sample this PC, poll running sources, compare, and prune."""
from collections import deque
import logging
import threading
import time

from controller.network import alerts, osinfo
from controller.network.collect import Collector

INTERVAL = 5
RING = 3600 // INTERVAL
GAP = INTERVAL * 4
log = logging.getLogger("securitylab.network")


class Traffic:
    """Rates come only from differences between two real counter readings."""

    def __init__(self, store, read=osinfo.interfaces):
        self.store, self.read = store, read
        self.lock = threading.Lock()
        self.points = deque(maxlen=RING)
        self.rows, self.error = [], None
        self.started = self.updated = None
        self.previous = {}
        self.minutes = {}

    def sample(self, now=None, tick=None):
        now, tick = now or time.time(), tick if tick is not None else time.monotonic()
        try:
            rows = self.read()
        except OSError as exc:
            with self.lock:
                self.error = str(exc.strerror or exc)
            return
        main = {row["id"] for row in rows if row["status"] == "up" and row["gateways"]}
        previous, self.previous = self.previous, {}
        totals = dict(rx=0.0, tx=0.0)
        measured = False
        for row in rows:
            row["main"] = row["id"] in main
            row["rx_rate"] = row["tx_rate"] = None
            if row["rx_bytes"] is None or row["tx_bytes"] is None:
                continue
            self.previous[row["id"]] = (tick, row)
            old = previous.get(row["id"])
            if not old:
                continue
            elapsed = tick - old[0]
            rx, tx = row["rx_bytes"] - old[1]["rx_bytes"], row["tx_bytes"] - old[1]["tx_bytes"]
            # A reset counter or a suspended PC is a gap, not a negative or averaged rate.
            if elapsed <= 0 or elapsed > GAP or rx < 0 or tx < 0:
                continue
            row["rx_rate"], row["tx_rate"] = rx / elapsed, tx / elapsed
            if row["main"]:
                totals["rx"] += row["rx_rate"]
                totals["tx"] += row["tx_rate"]
                measured = True
            changes = [max(0, (row[a] or 0) - (old[1][a] or 0)) + max(0, (row[b] or 0) - (old[1][b] or 0))
                       for a, b in (("rx_errors", "tx_errors"), ("rx_drops", "tx_drops"))]
            key = row["id"], int(now) // 60 * 60
            item = self.minutes.setdefault(key, [row["name"], row["main"], 0, 0, 0, 0, 0.0])
            for index, value in enumerate((rx, tx, *changes, elapsed), 2):
                item[index] += value
        with self.lock:
            self.error = None
            self.started = self.started or now
            self.updated = now
            self.rows = rows
            self.points.append((now, totals["rx"], totals["tx"]) if measured else (now, None, None))

    def flush(self, now=None, *, everything=False):
        """Write completed minutes. A partial current minute is written only when stopping."""
        current = int(now or time.time()) // 60 * 60
        done = [key for key in self.minutes if everything or key[1] < current]
        if not done:
            return False
        with self.store.write() as db:
            for key in done:
                name, main, rx, tx, errors, drops, seconds = self.minutes.pop(key)
                db.execute("""INSERT INTO net_traffic VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
                              rx=rx+excluded.rx, tx=tx+excluded.tx, errors=errors+excluded.errors,
                              drops=drops+excluded.drops, seconds=seconds+excluded.seconds, main=excluded.main""",
                           (*key, name, int(main), rx, tx, errors, drops, seconds))
        return True

    def snapshot(self):
        with self.lock:
            return dict(supported=osinfo.SUPPORTED, error=self.error, started_at=self.started, updated_at=self.updated,
                        interfaces=[dict(row) for row in self.rows], points=list(self.points))


class Monitor:
    def __init__(self, store, *, read=osinfo.interfaces, interval=INTERVAL):
        self.store, self.interval = store, interval
        self.traffic = Traffic(store, read)
        self.collector = Collector(store)
        # Held while one source is polled, so pausing or deleting waits for a consistent position.
        self.busy = threading.Lock()
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.thread = None
        self.pending = {}
        self.usage = deque(maxlen=RING)
        self.started = time.time()
        self.loop_ms = 0.0
        self.failures = 0
        self.pruned = 0.0
        self.checked = 0.0

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopping.clear()
        self.started = time.time()
        self.thread = threading.Thread(target=self.run, name="network-monitor", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(20)
        try:
            self.traffic.flush(everything=True)
        except Exception:
            log.warning("last traffic minute was not saved")

    @property
    def alive(self):
        return bool(self.thread and self.thread.is_alive() and not self.stopping.is_set())

    def run(self):
        following = time.monotonic()
        while not self.stopping.is_set():
            backlog = False
            try:
                backlog = self.tick()
                self.failures = 0
            except Exception as exc:
                # Keep collecting. Never log record content or paths.
                self.failures += 1
                log.warning("monitoring pass failed: %s", type(exc).__name__)
            following = max(following + self.interval, time.monotonic())
            # During catch-up, yield regularly instead of waiting a full interval.
            delay = 0.2 if backlog else max(0.0, following - time.monotonic())
            if backlog:
                following = time.monotonic()
            self.wake.wait(delay)
            self.wake.clear()

    def tick(self, now=None):
        """One pass. Returns True while a source still has unread bytes beyond this pass."""
        begun = time.perf_counter()
        stamp = now or time.time()
        if not self.traffic.points or stamp - self.traffic.points[-1][0] >= self.interval * 0.8:
            self.traffic.sample(now)
        if self.traffic.flush(now):
            alerts.local_traffic(self.store, now)
        backlog = False
        with self.store.read() as db:
            sources = [dict(row) for row in db.execute("SELECT * FROM net_sources WHERE state='running' ORDER BY created_at")]
        failure = None
        for source in sources:
            if self.stopping.is_set():
                break
            try:
                backlog |= self.poll(source["id"], now)
            except Exception as exc:
                failure = failure or exc
        if stamp - self.checked >= 30:
            self.checked = stamp
            alerts.check_state(self.store, now, since=int(self.started))
        if stamp - self.pruned >= 3600:
            self.pruned = stamp
            self.store.prune(now)
        self.usage.append((stamp, time.process_time(), osinfo.memory()))
        self.loop_ms = round((time.perf_counter() - begun) * 1000, 1)
        if failure:
            raise failure
        return backlog

    def poll(self, source_id, now=None):
        """Re-read the state under the lock. A failed source never stops the others."""
        with self.busy:
            with self.store.read() as db:
                row = db.execute("SELECT * FROM net_sources WHERE id=? AND state='running'", (source_id,)).fetchone()
            if not row:
                return False
            source, backlog = dict(row), False
            try:
                result = self.collector.poll(source, now)
                backlog = bool(result["backlog"] and result["pending"])
                self.pending[source_id] = dict(bytes=result["pending"], files=result["files"], skipped=result["skipped_files"],
                                               unreadable=result["unreadable"])
            except (OSError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else "로그 파일을 읽을 수 없습니다"
                with self.store.write() as db:
                    db.execute("UPDATE net_sources SET error=?, last_poll_at=? WHERE id=?",
                               (reason, int(now or time.time()), source_id))
            alerts.evaluate(self.store, source, now)
            return backlog

    def health(self):
        usage = list(self.usage)
        cpu = None
        if len(usage) > 1 and usage[-1][0] > usage[0][0]:
            import os
            window = usage[-min(len(usage), 60):]
            spent, elapsed = window[-1][1] - window[0][1], window[-1][0] - window[0][0]
            # Share of the whole machine, as Task Manager shows it.
            cpu = round(100 * spent / elapsed / (os.cpu_count() or 1), 2) if elapsed > 0 else None
        return dict(running=self.alive, started_at=self.started, last_pass_at=usage[-1][0] if usage else None,
                    interval=self.interval, pass_ms=self.loop_ms, failures=self.failures, cpu_percent=cpu,
                    memory_bytes=osinfo.memory(), storage=self.store.usage())
