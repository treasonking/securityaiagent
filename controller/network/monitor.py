"""One background thread: sample this PC, poll running sources, compare, and prune."""
from collections import deque
import logging
from operator import add, sub
import sqlite3
import threading
import time

from controller.network import alerts, osinfo
from controller.network.collect import Collector

INTERVAL = 5
RING = 3600 // INTERVAL
GAP = INTERVAL * 4
# The last save when stopping: attempts, and seconds between them. SQLite itself waits for a lock each time.
ATTEMPTS, RETRY = 3, 1
# Errors of the database file itself. No other write in the same pass can succeed either.
UNAVAILABLE = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR,
               sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN}
log = logging.getLogger("securitylab.network")


def unavailable(exc):
    return (getattr(exc, "sqlite_errorcode", None) or 0) & 0xff in UNAVAILABLE


class Traffic:
    """Rates come only from differences between two real counter readings."""

    def __init__(self, store, read=osinfo.interfaces):
        self.store, self.read = store, read
        self.lock = threading.Lock()
        self.points = deque(maxlen=RING)
        self.rows, self.error = [], None
        self.started = self.updated = None
        self.previous = {}
        # Measured but not yet committed, guarded by `lock`.
        self.minutes = {}
        # One save at a time. `stored` is what the database held for a row before the first attempt to write it,
        # and `waiting` the number of minutes in a batch that has not been committed.
        self.saving = threading.Lock()
        self.stored, self.waiting = {}, 0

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
        measured, added = False, []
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
            added.append(((row["id"], int(now) // 60 * 60), row["name"], row["main"], (rx, tx, *changes, elapsed)))
        with self.lock:
            for key, name, active, values in added:
                item = self.minutes.setdefault(key, [name, active, 0, 0, 0, 0, 0.0])
                item[2:] = map(add, item[2:], values)
            self.error = None
            self.started = self.started or now
            self.updated = now
            self.rows = rows
            self.points.append((now, totals["rx"], totals["tx"]) if measured else (now, None, None))

    def flush(self, now=None, *, everything=False):
        """Write completed minutes. A partial current minute is written only when stopping.

        Rows leave memory only after the commit. A retry writes the same final values again instead of
        adding to them, so even a commit whose result is unknown cannot count a minute twice.
        """
        current = int(now or time.time()) // 60 * 60
        with self.saving:
            with self.lock:
                batch = {key: tuple(item) for key, item in self.minutes.items() if everything or key[1] < current}
            if not batch:
                return False
            self.waiting = len({minute for _, minute in batch})
            with self.store.write() as db:
                for key, (name, main, *values) in batch.items():
                    if key not in self.stored:
                        row = db.execute("SELECT rx,tx,errors,drops,seconds FROM net_traffic WHERE interface=? AND minute=?",
                                         key).fetchone()
                        self.stored[key] = tuple(row) if row else (0,) * 5
                    db.execute("""INSERT INTO net_traffic VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET
                                  rx=excluded.rx, tx=excluded.tx, errors=excluded.errors, drops=excluded.drops,
                                  seconds=excluded.seconds, main=excluded.main""",
                               (*key, name, int(main), *map(add, self.stored[key], values)))
            with self.lock:
                for key, (_, _, *values) in batch.items():
                    del self.stored[key]
                    rest = list(map(sub, self.minutes[key][2:], values))
                    if any(rest):
                        self.minutes[key][2:] = rest  # Measured while this save was running.
                    else:
                        del self.minutes[key]
            self.waiting = 0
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
        for attempt in range(ATTEMPTS):
            try:
                self.traffic.flush(everything=True)
                return
            except Exception as exc:
                error = exc
            if attempt < ATTEMPTS - 1:
                time.sleep(RETRY)
        # Still in memory, so another stop() of this object can save them. They are lost when the process ends.
        log.warning("traffic of the last %d minute(s) was not saved: %s", self.traffic.waiting, type(error).__name__)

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
            now = time.monotonic()
            if now >= following:
                following = max(following + self.interval, now)
            # During catch-up, yield regularly instead of waiting a full interval. An early wake keeps the schedule.
            self.wake.wait(0.2 if backlog else following - now)
            self.wake.clear()

    def tick(self, now=None):
        """One pass. Returns True while a source still has unread bytes beyond this pass."""
        begun = time.perf_counter()
        stamp = now or time.time()
        # Distances, not differences: a clock that was set back must not pause any of these steps.
        if not self.traffic.points or abs(stamp - self.traffic.points[-1][0]) >= self.interval * 0.8:
            self.traffic.sample(now)
        failure = None

        def attempt(step, *args, **kwargs):
            """One failed step does not hold back the others, unless the database file itself is unavailable."""
            nonlocal failure
            if unavailable(failure):
                return None
            try:
                return step(*args, **kwargs)
            except Exception as exc:
                failure = exc if failure is None or unavailable(exc) else failure

        if attempt(self.traffic.flush, now):
            attempt(alerts.local_traffic, self.store, now)
        backlog = False
        for source in attempt(self.running) or ():
            if self.stopping.is_set():
                break
            backlog |= bool(attempt(self.poll, source, now))
        if abs(stamp - self.checked) >= 30:
            self.checked = stamp
            attempt(alerts.check_state, self.store, now, since=int(self.started))
        if abs(stamp - self.pruned) >= 3600:
            self.pruned = stamp
            attempt(self.store.prune, now)
        self.usage.append((stamp, time.process_time(), osinfo.memory()))
        self.loop_ms = round((time.perf_counter() - begun) * 1000, 1)
        if failure:
            raise failure
        return backlog

    def running(self):
        with self.store.read() as db:
            return [row[0] for row in db.execute("SELECT id FROM net_sources WHERE state='running' ORDER BY created_at")]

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
                    interval=self.interval, pass_ms=self.loop_ms, failures=self.failures,
                    unsaved_minutes=self.traffic.waiting, cpu_percent=cpu,
                    memory_bytes=osinfo.memory(), storage=self.store.usage())
