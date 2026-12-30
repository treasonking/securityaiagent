"""Synthetic inventory and logs only. Real adapter counters are read once and never published."""
from contextlib import contextmanager
from datetime import UTC, datetime
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from controller.network import alerts, assets, collect, osinfo, parsers, tools, views
from controller.network.api import Network
from controller.network.monitor import Monitor, Traffic
from controller.network.store import SCHEMA
from controller.repository import Repository
from scripts.serve_offline_logs import offline_app
from tests.test_dialogue import assistant, connect, login, mode  # noqa: F401
from tests.test_orchestration import run

NET = "/api/offline-logs/network"
NOW = 1_800_000_000
ROUTER = ("Router lease export\nHost Name,IP Address,MAC Address,Device Type\n"
          "desk-01,192.168.50.10,02-00-00-00-00-10,PC\nprinter,192.168.50.20,02:00:00:00:00:20,Printer\n")


def interface(rx=0, tx=0, **changes):
    return dict(dict(id="a", name="이더넷", description="", status="up", mac="02:00:00:00:00:10", ipv4=["192.168.50.10"], ipv6=[],
                     networks=["192.168.50.0/24"], gateways=["192.168.50.1"], unavailable=[], rx_bytes=rx, tx_bytes=tx,
                     rx_errors=0, tx_errors=0, rx_drops=0, tx_drops=0, speed=10**9), **changes)


@pytest.fixture
def net(tmp_path):
    return Network(Repository(tmp_path / "db" / "history.sqlite3"), read=lambda: [interface()])


@pytest.fixture
def logs(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    return folder


def add(net, folder, pattern, kind, *, name="테스트", start=True, nature="synthetic", silent=60, now=NOW):
    source = "src_" + secrets.token_hex(8)
    with net.store.write() as db:
        db.execute("INSERT INTO net_sources VALUES (?,?,?,?,?,?,'running',?,?,?,?,NULL,NULL,NULL)",
                   (source, name, str(folder), pattern, kind, nature, int(start), silent, now, now))
    with net.store.read() as db:
        row = dict(db.execute("SELECT * FROM net_sources WHERE id=?", (source,)).fetchone())
    net.monitor.collector.baseline(row, now)
    return source


def rows(net, query, *args):
    with net.store.read() as db:
        return [dict(row) for row in db.execute(query, args)]


def flow(ip, second, *, dst="8.8.8.8", sent=100, state="SF", port=443, uid=None, back=50):
    return json.dumps({"ts": NOW + second, "uid": uid or secrets.token_hex(4), "id.orig_h": ip, "id.resp_h": dst, "id.resp_p": port,
                       "proto": "tcp", "conn_state": state, "orig_bytes": sent, "resp_bytes": back}) + "\n"


def write(path, text, how="a"):
    with path.open(how, encoding="utf-8", newline="") as stream:
        stream.write(text)


def kinds(net):
    return [row["type"] for row in rows(net, "SELECT type FROM net_alerts ORDER BY rowid")]


# --- this PC ---------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows counters")
def test_real_interfaces_are_monotonic_and_complete():
    first = {row["id"]: row for row in osinfo.interfaces()}
    second = {row["id"]: row for row in osinfo.interfaces()}
    assert first and first.keys() == second.keys()
    for key, row in first.items():
        assert row["name"] and row["status"] in osinfo.STATUS.values()
        if not row["unavailable"]:
            assert second[key]["rx_bytes"] >= row["rx_bytes"] >= 0 and second[key]["tx_bytes"] >= row["tx_bytes"] >= 0
    assert osinfo.memory() > 1_000_000


def test_rates_gaps_and_unavailable_fields(net):
    readings = [interface(0, 0), interface(5000, 1000), interface(100, 100), interface(1100, 100),
                interface(None, None, unavailable=["rx_bytes"]), interface(9000, 900)]
    traffic = Traffic(net.store, lambda: [readings.pop(0)])
    for index, tick in enumerate((0, 5, 10, 15, 20, 25)):
        traffic.sample(NOW + tick, tick)
        row = traffic.snapshot()["interfaces"][0]
        assert (row["rx_rate"], row["tx_rate"]) == {1: (1000, 200), 3: (200, 0)}.get(index, (None, None))
    traffic.read = lambda: [interface(99999, 99999)]
    traffic.sample(NOW + 4000, 4000)  # resumed from sleep
    assert traffic.points[-1][1] is None
    traffic.flush(NOW + 4100)
    assert rows(net, "SELECT rx,tx,seconds FROM net_traffic") == [dict(rx=6000, tx=1000, seconds=10)]

    def denied():
        raise OSError(5, "액세스가 거부되었습니다")

    traffic.read = denied
    traffic.sample(NOW + 4105, 4105)
    data = traffic.snapshot()
    assert data["error"] == "액세스가 거부되었습니다" and data["interfaces"]
    assert len(traffic.points) <= traffic.points.maxlen


# --- saving this PC's traffic. Every failure below is a real SQLite error in a temporary database.

FIRST = "SELECT RAISE(ABORT, 'first') WHERE NEW.interface='a'"
MIDDLE = "SELECT RAISE(ABORT, 'middle') WHERE NEW.interface='b'"
# A deferred foreign key is only checked by COMMIT itself.
COMMIT = "INSERT INTO probe VALUES ('missing')"
FAULTS = pytest.mark.parametrize("fault", [FIRST, MIDDLE, COMMIT], ids=["first-insert", "middle-insert", "commit"])
TOTALS = "SELECT interface,minute,rx,tx,errors,drops,seconds FROM net_traffic ORDER BY interface,minute"


def break_saving(net, action):
    with net.store.write() as db:
        db.execute("CREATE TABLE IF NOT EXISTS probe (id TEXT REFERENCES net_sources(id) DEFERRABLE INITIALLY DEFERRED)")
        db.execute(f"CREATE TRIGGER fault BEFORE INSERT ON net_traffic BEGIN {action}; END")


def repair_saving(net):
    with net.store.write() as db:
        db.execute("DROP TRIGGER fault")


def counters(net):
    """Three adapters whose counters grow by a known amount per second of the given clock."""
    speeds = dict(a=100, b=10, c=1)
    traffic = net.monitor.traffic
    traffic.clock = 0
    traffic.read = lambda: [interface(traffic.clock * speed, traffic.clock * speed * 2, id=key, name=key, rx_errors=traffic.clock)
                            for key, speed in speeds.items()]
    return traffic


def advance(traffic, until):
    while traffic.clock < until:
        traffic.clock += 5
        traffic.sample(NOW + traffic.clock, traffic.clock)


def expected(*spans):
    """`spans` are (minute index, measured seconds)."""
    return [dict(interface=key, minute=NOW + 60 * index, rx=speed * span, tx=2 * speed * span, errors=span, drops=0, seconds=span)
            for key, speed in dict(a=100, b=10, c=1).items() for index, span in spans]


@FAULTS
def test_failed_save_keeps_minutes_and_retry_stores_them_once(net, fault):
    traffic = counters(net)
    advance(traffic, 115)
    break_saving(net, fault)
    for _ in range(3):
        with pytest.raises(sqlite3.IntegrityError):
            traffic.flush(NOW + 120)
        assert rows(net, TOTALS) == [] and len(traffic.minutes) == 6
    repair_saving(net)
    # The first reading at second 5 is only a baseline.
    assert traffic.flush(NOW + 120) and rows(net, TOTALS) == expected((0, 50), (1, 60))
    assert not traffic.minutes and not traffic.flush(NOW + 120) and rows(net, TOTALS) == expected((0, 50), (1, 60))


@FAULTS
def test_measurements_continue_through_repeated_failures(net, fault):
    traffic = counters(net)
    break_saving(net, fault)
    for second in range(5, 305, 5):
        advance(traffic, second)
        if second >= 60:
            with pytest.raises(sqlite3.IntegrityError):
                traffic.flush(NOW + second)
    repair_saving(net)
    traffic.flush(NOW + 300)
    assert rows(net, TOTALS) == expected((0, 50), (1, 60), (2, 60), (3, 60), (4, 60))
    advance(traffic, 355)
    traffic.flush(NOW + 360)
    assert rows(net, TOTALS)[:6] == expected((0, 50), (1, 60), (2, 60), (3, 60), (4, 60), (5, 60))[:6]


def test_unknown_commit_result_is_not_counted_twice(net, monkeypatch):
    traffic = counters(net)
    advance(traffic, 55)
    write_real = net.store.write

    @contextmanager
    def reported_as_failed():
        with write_real() as db:
            yield db
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as patch:
        patch.setattr(net.store, "write", reported_as_failed)
        with pytest.raises(sqlite3.OperationalError):
            traffic.flush(NOW + 60)
    assert traffic.flush(NOW + 60) and rows(net, TOTALS) == expected((0, 50))


def test_partial_minute_with_an_unknown_result_survives_an_ordinary_save(net, monkeypatch):
    """Stopping writes the current minute too. If that result is unknown, a later save of older minutes must not forget it."""
    traffic = counters(net)
    advance(traffic, 85)
    write_real = net.store.write

    @contextmanager
    def reported_as_failed():
        with write_real() as db:
            yield db
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as patch:
        patch.setattr(net.store, "write", reported_as_failed)
        with pytest.raises(sqlite3.OperationalError):
            traffic.flush(NOW + 85, everything=True)
    traffic.flush(NOW + 90)
    advance(traffic, 115)
    traffic.flush(NOW + 120)
    assert rows(net, TOTALS) == expected((0, 50), (1, 60)) and not traffic.stored


def test_samples_during_a_save_are_neither_lost_nor_repeated(net, monkeypatch):
    traffic = counters(net)
    advance(traffic, 30)
    write_real = net.store.write

    @contextmanager
    def slow():
        with write_real() as db:
            yield db
            advance(traffic, traffic.clock + 10)

    with monkeypatch.context() as patch:
        patch.setattr(net.store, "write", slow)
        traffic.flush(NOW + 30, everything=True)
    assert rows(net, TOTALS) == expected((0, 25))
    traffic.flush(NOW + 60)
    assert rows(net, TOTALS) == expected((0, 35))


def test_concurrent_sampling_and_failing_saves_match_the_counters(net):
    traffic = counters(net)
    write_real, turn = net.store.write, iter(range(10**6))

    @contextmanager
    def unreliable():
        number = next(turn)
        with write_real() as db:
            yield db
            if number % 3 == 0:
                raise sqlite3.OperationalError("disk full")

    net.store.write = unreliable
    failures = []

    def save():
        while not finished.is_set():
            try:
                traffic.flush(NOW + traffic.clock, everything=True)
            except sqlite3.OperationalError:
                failures.append(1)
            except Exception as exc:
                failures.append(exc)

    finished = threading.Event()
    threads = [threading.Thread(target=save) for _ in range(2)]
    [thread.start() for thread in threads]
    for _ in range(100):
        advance(traffic, traffic.clock + 30)
        time.sleep(.003)
    finished.set()
    [thread.join(20) for thread in threads]
    net.store.write = write_real
    traffic.flush(NOW, everything=True)
    assert set(failures) == {1}
    assert rows(net, "SELECT interface,sum(rx) rx,sum(tx) tx,sum(errors) errors,sum(seconds) seconds FROM net_traffic GROUP BY 1") == [
        dict(interface=key, rx=speed * 2995, tx=speed * 5990, errors=2995, seconds=2995) for key, speed in dict(a=100, b=10, c=1).items()]


def test_last_save_when_stopping(net, monkeypatch, caplog):
    monkeypatch.setattr("controller.network.monitor.RETRY", 0)
    traffic = counters(net)
    advance(traffic, 30)
    write_real, calls = net.store.write, []

    def busy():
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return write_real()

    monkeypatch.setattr(net.store, "write", busy)
    net.monitor.stop()
    assert len(calls) == 3 and rows(net, TOTALS) == expected((0, 25)) and not caplog.records
    # Another run of the application inside the same minute adds to the stored part.
    again = Network(Repository(net.store.repo.path))
    traffic = counters(again)
    traffic.clock = 30
    advance(traffic, 55)
    again.monitor.stop()
    assert rows(net, TOTALS) == expected((0, 45))


def test_unsaved_last_minutes_are_reported_and_kept(net, monkeypatch, caplog):
    monkeypatch.setattr("controller.network.monitor.RETRY", 0)
    traffic = counters(net)
    advance(traffic, 90)
    break_saving(net, MIDDLE)
    net.monitor.stop()
    assert rows(net, TOTALS) == [] and "2 minute" in caplog.text
    repair_saving(net)
    net.monitor.stop()
    assert rows(net, TOTALS) == expected((0, 50), (1, 35))


def test_failing_traffic_save_does_not_stop_log_collection(net, logs):
    traffic = counters(net)
    advance(traffic, 55)
    write(logs / "conn.log", flow("192.168.50.10", 1))
    add(net, logs, "conn.log", "zeek")
    break_saving(net, MIDDLE)
    for second in (60, 65):
        with pytest.raises(sqlite3.IntegrityError):
            net.monitor.tick(NOW + second)
    assert len(rows(net, "SELECT id FROM net_events")) == 1 and net.monitor.health()["unsaved_minutes"] == 1
    net.monitor.failures = 2
    assert "오류가 2회 연속" in str(tools.Reader(net).read("get_monitor_health"))
    net.monitor.failures = 0
    assert "오류가" not in str(tools.Reader(net).read("get_monitor_health"))
    repair_saving(net)
    net.monitor.tick(NOW + 70)
    assert rows(net, TOTALS)[0] == expected((0, 50))[0] and net.monitor.health()["unsaved_minutes"] == 0


def test_unavailable_database_ends_the_pass_early_and_recovers(net, logs):
    """A real lock from another connection. Waiting once per step would delay the next reading."""
    traffic = counters(net)
    advance(traffic, 55)
    write(logs / "conn.log", flow("192.168.50.10", 1))
    for number in range(3):
        add(net, logs, f"conn{number or ''}.log", "zeek", name=f"출처 {number}")
    connect_real, waits = net.store.repo._connect, []

    @contextmanager
    def impatient():
        with connect_real() as db:
            db.execute("PRAGMA busy_timeout=20")
            waits.append(1)
            yield db

    net.store.repo._connect = impatient
    other = sqlite3.connect(net.store.repo.path, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as error:
            net.monitor.tick(NOW + 60)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY and len(waits) == 1
        assert net.monitor.usage and net.monitor.traffic.waiting == 1
        other.execute("ROLLBACK")
    finally:
        other.close()
    net.monitor.tick(NOW + 65)
    assert rows(net, TOTALS)[0] == expected((0, 50))[0] and len(rows(net, "SELECT id FROM net_events")) == 1


def test_clock_set_back_does_not_pause_measuring(net):
    for now in (NOW, NOW + 5, NOW - 3600, NOW - 3595):
        net.monitor.tick(now)
    assert len(net.monitor.traffic.points) == 4


def virtual_passes(monkeypatch, *, wakes=(), cost=0.0, first=0.0, backlog=0, until=120.0):
    """Start times of every pass of the real loop on a virtual monotonic clock that begins at 100 seconds."""
    clock, wakes, started = SimpleNamespace(now=100.0), sorted(wakes), []
    monitor = Monitor(None, read=lambda: [], interval=5)
    monkeypatch.setattr("controller.network.monitor.time", SimpleNamespace(monotonic=lambda: clock.now))

    class Wake:
        def wait(self, timeout):
            assert timeout >= 0 and len(started) < 50
            due = clock.now + timeout
            # Like threading.Event: a wake-up set during the pass ends the wait at once.
            clock.now = max(clock.now, wakes.pop(0)) if wakes and wakes[0] < due else due
            if clock.now > until:
                monitor.stopping.set()

        def clear(self):
            pass

    def tick():
        started.append(clock.now)
        clock.now += first if first and len(started) == 1 else cost
        return len(started) <= backlog

    monitor.wake, monitor.tick = Wake(), tick
    monitor.run()
    return started


@pytest.mark.parametrize("options,expected", [
    (dict(), [100, 105, 110, 115, 120]),
    (dict(cost=.25), [100, 105, 110, 115, 120]),
    # Early passes are extra. The pass due at 105 still starts at 105, and so do all later ones.
    (dict(wakes=[101, 102.5, 104.75]), [100, 101, 102.5, 104.75, 105, 110, 115, 120]),
    (dict(wakes=[101, 102.5, 112], cost=.25), [100, 101, 102.5, 105, 110, 112, 115, 120]),
    # Constant wake-ups, as when many sources are registered, cannot push the schedule away.
    (dict(wakes=[101, 103, 106, 108, 111, 113, 116, 118]), [100, 101, 103, 105, 106, 108, 110, 111, 113, 115, 116, 118, 120]),
    # An early pass still running at 105 takes the place of that pass. The one at 110 is not moved.
    (dict(wakes=[104.5], cost=1), [100, 104.5, 110, 115, 120]),
    # Unread rows are followed up quickly without moving the schedule.
    (dict(backlog=3), [100, 100.2, 100.4, 100.6, 105, 110, 115, 120]),
    # After one slow pass the next starts at once, then every 5 seconds. Missed ones are not made up in a burst.
    (dict(first=12), [100, 112, 117]),
])
def test_waking_the_collector_does_not_postpone_the_next_pass(monkeypatch, options, expected):
    """Registering or resuming sources wakes the collector early. Regular passes keep their planned times."""
    assert virtual_passes(monkeypatch, **options) == pytest.approx(expected)


# --- parsers ----------------------------------------------------------------

def test_supported_formats():
    state = {}
    assert parsers.parse("winfw", "#Fields: date time action protocol src-ip dst-ip src-port dst-port size path", state, 1) is None
    event = parsers.parse("winfw", "2027-01-15 17:00:00 DROP TCP 192.168.50.9 192.168.50.10 50000 445 52 RECEIVE", state, 2)
    assert (event.action, event.src, event.port, event.sent) == ("deny", "192.168.50.9", 445, None)
    assert event.stamp == round(datetime(2027, 1, 15, 17).timestamp() * 1e6)
    with pytest.raises(ValueError, match="유실"):
        parsers.parse("winfw", "2027-01-15 17:00:00 INFO-EVENTS-LOST - - - - - 3 -", state, 3)
    with pytest.raises(ValueError, match="머리글"):
        parsers.parse("winfw", "2027-01-15 17:00:00 DROP TCP a b 1 2 3 -", {}, 1)

    state = {}
    assert parsers.parse("auth", '"TimeCreated","Id","RecordId","TargetUserName","IpAddress"', state, 1) is None
    event = parsers.parse("auth", '"2027-01-15T08:00:00Z","4625","77","demo","192.168.50.9"', state, 2)
    assert (event.action, event.actor, event.native) == ("failure", "demo", "record:77")
    assert parsers.parse("auth", '"2027-01-15T08:00:00Z","4634","78","demo",""', state, 3) is None
    assert parsers.parse("auth", '{"TimeCreated":"2027-01-15T08:00:00Z","Id":4624,"TargetUserName":"demo"}', {}, 1).action == "success"

    event = parsers.parse("suricata", json.dumps(dict(timestamp="2027-01-15T08:00:00.5+0900", event_type="flow", src_ip="192.168.50.9",
        dest_ip="1.1.1.1", dest_port=53, proto="UDP", flow=dict(bytes_toserver=10, bytes_toclient=20, pkts_toclient=1))), {}, 1)
    assert (event.sent, event.received, event.answered) == (10, 20, True)
    assert parsers.parse("suricata", '{"event_type":"stats"}', {}, 1) is None
    event = parsers.parse("suricata", json.dumps(dict(timestamp="2027-01-15T08:00:00+0900", event_type="alert", src_ip="192.168.50.9",
        dest_ip="1.1.1.1", alert=dict(action="blocked", signature="never stored"))), {}, 1)
    assert event.action == "deny" and "never stored" not in repr(event)

    event = parsers.parse("zeek", '{"ts":1800000000.25,"mac":"02:00:00:00:00:09","assigned_addr":"192.168.50.9","host_name":"tv"}', {}, 1)
    assert (event.mac, event.host, event.stamp) == ("02:00:00:00:00:09", "tv", 1_800_000_000_250_000)
    state = {}
    assert parsers.parse("dhcp", "Microsoft DHCP Service Activity Log", state, 1) is None
    parsers.parse("dhcp", "ID,Date,Time,Description,IP Address,Host Name,MAC Address,User Name", state, 2)
    event = parsers.parse("dhcp", "10,01/15/27,17:00:00,Assign,192.168.50.9,tv.lan,020000000009,", state, 3)
    assert (event.src, event.mac) == ("192.168.50.9", "02:00:00:00:00:09")
    assert parsers.parse("dhcp", "24,01/15/27,17:00:00,Cleanup,,,,", state, 4) is None


@pytest.mark.parametrize("kind,text", [
    ("zeek", "{"), ("zeek", "[]"), ("zeek", '{"ts":"x","conn_state":"SF"}'), ("zeek", '{"ts":-5,"conn_state":"SF"}'),
    ("zeek", '{"ts":1,"conn_state":"SF","id.orig_h":"999.1.1.1"}'), ("suricata", "{}"), ("suricata", '{"event_type":"flow","timestamp":"2027-01-01T00:00:00Z"}'),
    ("auth", "a,b,c"), ("auth", '{"Id":4625,"TimeCreated":"2027-01-01T00:00:00Z"}'), ("securitylab", "{}"),
    ("zeek", '{"ts":1,"mac":"ff:ff:ff:ff:ff:ff","assigned_addr":"192.168.1.1"}'), ("zeek", '{"ts":1e30,"conn_state":"SF"}'),
    ("zeek", '{"ts":1,"conn_state":["SF"]}'), ("zeek", '{"ts":1,"conn_state":{}}'),
])
def test_damaged_lines_have_a_reason(kind, text):
    with pytest.raises(ValueError) as error:
        parsers.parse(kind, text, {}, 1)
    assert str(error.value)


# --- continuous collection --------------------------------------------------

def test_append_partial_line_restart_and_original_untouched(net, logs, tmp_path):
    path = logs / "conn.log"
    write(path, flow("192.168.50.10", 1))
    source = add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 5)
    assert len(rows(net, "SELECT id FROM net_events")) == 1
    line = flow("192.168.50.10", 6)
    write(path, line[:30])
    net.monitor.tick(NOW + 10)
    assert len(rows(net, "SELECT id FROM net_events")) == 1 and net.monitor.pending[source]["bytes"] == 30
    write(path, line[30:] + "broken\n" + flow("192.168.50.10", 7))
    before = path.read_bytes(), path.stat().st_mtime_ns

    # A new process continues from the stored position.
    again = Network(Repository(tmp_path / "db" / "history.sqlite3"), read=lambda: [interface()])
    again.monitor.tick(NOW + 15)
    assert len(rows(again, "SELECT id FROM net_events")) == 3
    bad = rows(again, "SELECT line,reason,file FROM net_excluded")
    assert bad == [dict(line=3, reason="JSON 구문 오류 (열 1)", file="conn.log")]
    assert rows(again, "SELECT offset,line FROM net_files") == [dict(offset=len(before[0]), line=4)]
    again.monitor.tick(NOW + 20)
    assert rows(again, "SELECT sum(accepted) a,sum(excluded) e,sum(duplicates) d,sum(bytes) b FROM net_ingest") == [
        dict(a=3, e=1, d=0, b=len(before[0]))]
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_only_new_content_is_read(net, logs, monkeypatch):
    path = logs / "conn.log"
    write(path, "".join(flow("192.168.50.10", i) for i in range(2000)))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 3000)
    seen = []
    original = collect.open_shared

    class Counting:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.stream.close()

        def seek(self, position):
            return self.stream.seek(position)

        def read(self, size):
            data = self.stream.read(size)
            seen.append(len(data))
            return data

    monkeypatch.setattr(collect, "open_shared", lambda path: Counting(original(path)))
    net.monitor.tick(NOW + 3005)
    assert not seen
    write(path, flow("192.168.50.10", 3006))
    net.monitor.tick(NOW + 3010)
    assert len(rows(net, "SELECT id FROM net_events")) == 2001 and sum(seen) < 3000


@pytest.mark.parametrize("target", ["conn.log.1", "archive-old.txt"])
def test_rename_rotation_drains_old_file(net, logs, target):
    path = logs / "conn.log"
    write(path, flow("192.168.50.10", 1))
    add(net, logs, "conn.log*", "zeek")
    net.monitor.tick(NOW + 5)
    write(path, flow("192.168.50.10", 6))
    path.rename(logs / target)
    write(path, flow("192.168.50.10", 8))
    net.monitor.tick(NOW + 10)
    assert len(rows(net, "SELECT id FROM net_events")) == 3
    write(logs / target, flow("192.168.50.10", 9))
    net.monitor.tick(NOW + 15)
    net.monitor.tick(NOW + 20)
    assert len(rows(net, "SELECT id FROM net_events")) == 4
    assert rows(net, "SELECT sum(duplicates) d FROM net_ingest") == [dict(d=0)] and "data_gap" not in kinds(net)


def test_copy_truncate_rewrite_and_lost_tail(net, logs):
    path = logs / "eve.json"
    text = "".join(flow("192.168.50.10", i) for i in range(5))
    write(path, text)
    add(net, logs, "eve.json*", "zeek")
    net.monitor.tick(NOW + 10)
    late = flow("192.168.50.10", 11)
    write(logs / "eve.json.1", text + late)
    write(path, flow("192.168.50.10", 12), "w")
    net.monitor.tick(NOW + 15)
    assert len(rows(net, "SELECT id FROM net_events")) == 7
    assert rows(net, "SELECT sum(duplicates) d FROM net_ingest") == [dict(d=0)]
    # Grew past the saved position between two passes, but with different content.
    write(path, "".join(flow("192.168.50.11", 20 + i) for i in range(9)), "w")
    net.monitor.tick(NOW + 20)
    assert len(rows(net, "SELECT id FROM net_events")) == 16
    write(path, "unfinished")
    net.monitor.tick(NOW + 25)
    path.unlink()
    net.monitor.tick(NOW + 30)
    gap = rows(net, "SELECT detail FROM net_alerts WHERE type='data_gap'")
    assert len(gap) == 1 and "10바이트" in json.loads(gap[0]["detail"])["observed"]


def test_duplicates_conflicts_and_repeated_lines(net, logs):
    base = dict(id="A", time="2027-01-15T08:00:00Z", type="auth", account="demo", result="failure")
    path = logs / "events.jsonl"
    for item in (base, base, dict(base, account="other"), dict(base, id="B")):
        write(path, json.dumps(item) + "\n")
    add(net, logs, "events.jsonl", "securitylab")
    net.monitor.tick(NOW)
    assert rows(net, "SELECT accepted,duplicates,excluded FROM net_ingest") == [dict(accepted=2, duplicates=1, excluded=1)]
    assert rows(net, "SELECT reason FROM net_excluded") == [dict(reason="서로 다른 내용의 중복 ID")]
    write(logs / "fw.log", "#Fields: date time action protocol src-ip dst-ip src-port dst-port size\n"
          + "2027-01-15 17:00:00 DROP ICMP 192.168.50.9 192.168.50.10 - - 60\n" * 3)
    add(net, logs, "fw.log", "winfw", name="fw")
    net.monitor.tick(NOW + 5)
    assert len(rows(net, "SELECT id FROM net_events WHERE kind='firewall'")) == 3


def test_from_end_keeps_header_and_skips_history(net, logs):
    path = logs / "fw.log"
    write(path, "#Version: 1.5\n#Fields: date time action protocol src-ip dst-ip src-port dst-port size\n"
          "2027-01-15 17:00:00 DROP TCP 192.168.50.9 192.168.50.10 1 2 60\n")
    add(net, logs, "fw.log", "winfw", start=False)
    net.monitor.tick(NOW)
    assert not rows(net, "SELECT id FROM net_events")
    write(path, "2027-01-15 17:00:01 DROP TCP 192.168.50.9 192.168.50.10 1 3 60\n")
    net.monitor.tick(NOW + 5)
    assert rows(net, "SELECT port,line FROM net_events") == [dict(port=3, line=None)]


def test_long_line_encoding_and_bounded_pass(net, logs):
    path = logs / "conn.log"
    path.write_bytes(b"x" * (collect.CHUNK + 50) + b"\n\xff\xfe\n" + flow("192.168.50.10", 1).encode())
    source = add(net, logs, "conn.log", "zeek")
    with net.store.read() as db:
        row = dict(db.execute("SELECT * FROM net_sources WHERE id=?", (source,)).fetchone())
    result = net.monitor.collector.poll(row, NOW, budget=1)
    assert result["backlog"] and result["pending"]
    net.monitor.tick(NOW)
    assert [r["reason"] for r in rows(net, "SELECT reason FROM net_excluded ORDER BY id")] == ["행 길이 한도 초과", "UTF-8 인코딩 오류"]
    assert len(rows(net, "SELECT id FROM net_events")) == 1


def test_failed_transaction_keeps_position(net, logs, monkeypatch):
    write(logs / "conn.log", flow("192.168.50.10", 1))
    add(net, logs, "conn.log", "zeek")

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(alerts, "news", fail)
        with pytest.raises(sqlite3.OperationalError):
            net.monitor.tick(NOW)
    assert not rows(net, "SELECT id FROM net_events") and rows(net, "SELECT offset FROM net_files") == [dict(offset=0)]
    net.monitor.tick(NOW + 5)
    assert len(rows(net, "SELECT id FROM net_events")) == 1


def test_stop_before_the_threshold_check_does_not_lose_the_alert(net, logs, monkeypatch):
    other = logs / "other"
    other.mkdir()
    write(logs / "lab.jsonl", "".join(json.dumps(dict(id=f"F{i}", time=datetime.fromtimestamp(NOW + i, UTC).isoformat(), type="firewall",
          device="node", src_ip="192.168.50.9", dst_port=2000 + i, action="deny", bytes_sent=0)) + "\n" for i in range(12)))
    add(net, logs, "lab.jsonl", "securitylab")
    write(other / "conn.log", flow("192.168.50.20", 1))
    add(net, other, "conn.log", "zeek", name="다른 출처")

    def killed(*args, **kwargs):
        raise RuntimeError("stopped")

    with monkeypatch.context() as patch:
        patch.setattr(alerts, "evaluate", killed)
        with pytest.raises(RuntimeError):
            net.monitor.tick(NOW + 60)
    # Rows of both sources are stored, and the first source's failure did not hold back the second.
    assert len(rows(net, "SELECT id FROM net_events")) == 13 and "deny_increase" not in kinds(net)
    again = Network(Repository(net.store.repo.path), read=lambda: [interface()])
    again.monitor.tick(NOW + 65)
    assert kinds(net).count("deny_increase") == 1 and rows(net, "SELECT id FROM net_events")[12:] and not rows(net, "SELECT * FROM net_pending")
    again.monitor.tick(NOW + 70)
    assert rows(net, "SELECT count FROM net_alerts WHERE type='deny_increase'") == [dict(count=1)]


@pytest.mark.parametrize("value", ["\\\\server\\share", "//server/share", "relative", "C:\\missing-folder-x", "\\\\?\\C:\\Windows", ""])
def test_folder_must_be_local(value):
    with pytest.raises(ValueError):
        collect.folder_path(value)


@pytest.mark.parametrize("value", ["*", "*.*", "..\\x.log", "a/b", "[a]*.log", "", "??"])
def test_pattern_names_selected_files(value):
    with pytest.raises(ValueError):
        collect.pattern_text(value)


# --- identity and alerts ----------------------------------------------------

def load(net, text=ROUTER, form="csv", label="router", mapping=None, managed=True):
    with net.store.write() as db:
        return assets.import_rows(db, text, form, mapping or assets.guess(assets.load(text, form)[0]),
                                  label=label, nature="synthetic", managed=managed)


def test_import_is_idempotent_and_keeps_operator_fields(net):
    first, _ = load(net)
    assert (first["assets"], first["created"]) == (2, 2)
    asset = rows(net, "SELECT id FROM net_assets WHERE name='desk-01'")[0]["id"]
    with net.store.write() as db:
        assets.update(db, asset, dict(name="회계 PC", note="담당자 확인", trusted=True))
    second, changes = load(net, ROUTER.replace("desk-01,192.168.50.10", "renamed,192.168.50.30"))
    assert (second["created"], second["matched"]) == (0, 2) and {c["kind"] for c in changes} == {"ip", "host"}
    kept = rows(net, "SELECT name,note,trusted,last_seen FROM net_assets WHERE id=?", asset)[0]
    # A listing without an observation time is not an observation.
    assert kept == dict(name="회계 PC", note="담당자 확인", trusted=1, last_seen=None)
    data = json.dumps({"devices": [{"ipAddress": "192.168.50.77", "tag": "x"}, {"ipAddress": "bad"}, {}]})
    third, _ = load(net, data, "json", "nms")
    assert (third["created"], third["excluded"]) == (1, 2)
    again, _ = load(net, data, "json", "nms")
    assert again["created"] == 0


def test_same_address_alone_never_joins_devices(net, logs):
    load(net)
    other = "ip,mac\n192.168.50.20,02:00:00:00:00:99\n"
    result, changes = load(net, other, label="switch")
    assert result["created"] == 1 and changes[0]["kind"] == "mac"
    result, _ = load(net, "ip,name\n192.168.50.10,unknown\n", label="sheet")
    assert result["created"] == 1
    with net.store.read() as db:
        listed = assets.listing(db, state="duplicates")
    assert {row["name"] for row in listed["items"]} == {"desk-01", "unknown"}
    # A log that carries only the address is a provisional match and adds no identifiers.
    write(logs / "conn.log", flow("192.168.50.10", 1))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 5)
    row = rows(net, "SELECT a.basis,a.name FROM net_events e JOIN net_assets a ON a.id=e.asset_id")[0]
    assert row["basis"] == "ip"


def test_merge_keeps_notes_and_evidence(net, logs):
    write(logs / "conn.log", flow("192.168.50.70", 1))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 5)
    loose = rows(net, "SELECT id FROM net_assets")[0]["id"]
    with net.store.write() as db:
        assets.update(db, loose, dict(note="먼저 본 장비"))
    load(net, "ip,mac,name\n192.168.50.70,02:00:00:00:00:70,camera\n")
    target = rows(net, "SELECT id FROM net_assets WHERE name='camera'")[0]["id"]
    with net.store.write() as db:
        assets.merge(db, loose, target)
        detail = assets.detail(db, target)
    assert detail["note"] == "먼저 본 장비" and detail["events"] and detail["alerts"] and detail["last_seen"] == NOW + 1
    assert rows(net, "SELECT src,dst FROM net_links") == [dict(src=target, dst="external")]
    load(net, "ip,mac,name\n192.168.50.80,02:00:00:00:00:80,sensor\n", label="b")
    with net.store.write() as db:
        bare, _ = assets.Directory(db, "x", "synthetic", monitored=False).observe(NOW, "192.168.50.80")
        assets.merge(db, rows(net, "SELECT id FROM net_assets WHERE name='sensor'")[0]["id"], bare)
        assert assets.detail(db, bare)["name"] == "sensor"


def test_shared_address_filter_on_a_large_inventory(net):
    load(net, "ip,mac\n" + "".join(f"10.0.{i // 250}.{i % 250 + 1},02:00:00:00:{i >> 8:02x}:{i & 255:02x}\n" for i in range(2999)), label="large")
    load(net, "ip\n10.0.0.1\n", label="addresses")
    with net.store.read() as db:
        begun = time.perf_counter()
        found = assets.listing(db, state="duplicates")
        assert time.perf_counter() - begun < 5
    assert found["total"] == 2 and found["counts"]["total"] == 3000


def test_new_device_identity_change_and_trust(net, logs):
    load(net)
    path = logs / "dhcp.log"
    lease = '{{"ts":{0},"mac":"{1}","assigned_addr":"{2}","host_name":"{3}"}}\n'
    write(path, lease.format(NOW, "02:00:00:00:00:10", "192.168.50.10", "desk-01") + lease.format(NOW, "02:00:00:00:00:55", "192.168.50.55", "tablet"))
    add(net, logs, "dhcp.log", "zeek")
    net.monitor.tick(NOW + 5)
    found = rows(net, "SELECT * FROM net_alerts")
    assert [row["type"] for row in found] == ["new_asset"]
    detail = json.loads(found[0]["detail"])
    assert "악성 여부는 판단하지" in detail["reason"] and detail["evidence"][0]["file"] == "dhcp.log"
    assert "192.168" not in detail["plain"] and "tablet" not in detail["plain"]
    with net.store.write() as db:
        assets.update(db, found[0]["asset_id"], dict(trusted=True))
    assert rows(net, "SELECT status FROM net_alerts") == [dict(status="reviewed")]
    write(path, lease.format(NOW + 9, "02:00:00:00:00:55", "192.168.50.56", "tablet"))
    write(path, lease.format(NOW + 9, "02:00:00:00:00:66", "192.168.50.10", "phone"))
    net.monitor.tick(NOW + 10)
    changed = rows(net, "SELECT detail FROM net_alerts WHERE type='identity_change'")
    text = " ".join(json.loads(row["detail"])["observed"] for row in changed)
    assert "192.168.50.55 → 192.168.50.56" in text and "02:00:00:00:00:10 → 02:00:00:00:00:66" in text


def test_lease_names_the_device_first_seen_by_address(net, logs):
    lease = '{{"ts":{0},"mac":"{1}","assigned_addr":"{2}","host_name":"{3}"}}\n'
    write(logs / "conn.log", "".join(flow(f"192.168.50.{n}", 1) for n in (70, 71, 72)))
    add(net, logs, "conn.log", "zeek", name="연결")
    net.monitor.tick(NOW + 5)
    ids = {row["name"]: row["id"] for row in rows(net, "SELECT id,name FROM net_assets")}
    with net.store.write() as db:
        assets.update(db, ids["192.168.50.71"], dict(note="확인 중"))
    # The same moment, a record the operator already described, and an address seen an hour earlier.
    write(logs / "dhcp.log", lease.format(NOW + 3, "02:00:00:00:00:70", "192.168.50.70", "tablet")
          + lease.format(NOW + 3, "02:00:00:00:00:71", "192.168.50.71", "phone")
          + lease.format(NOW + 3600, "02:00:00:00:00:72", "192.168.50.72", "laptop"))
    add(net, logs, "dhcp.log", "zeek", name="할당")
    net.monitor.tick(NOW + 3605)
    found = {row["name"]: row for row in rows(net, "SELECT * FROM net_assets")}
    assert set(found) == {"tablet", "phone", "laptop", "192.168.50.71", "192.168.50.72"}
    assert found["tablet"]["id"] == ids["192.168.50.70"] and found["tablet"]["basis"] == "lease"
    alerts_by = rows(net, "SELECT asset_id FROM net_alerts WHERE type='new_asset'")
    assert [row["asset_id"] for row in alerts_by].count(found["tablet"]["id"]) == 1 and len(alerts_by) == 5
    assert not rows(net, "SELECT 1 FROM net_alerts WHERE type='identity_change'")


def test_scan_targets_and_public_peers_are_not_devices(net, logs):
    write(logs / "conn.log", "".join(flow("192.168.50.10", i, dst=f"192.168.50.{100 + i}", state="S0") for i in range(20))
          + flow("192.168.50.10", 30, dst="192.168.50.5") + flow("9.9.9.9", 31, dst="192.168.50.10") + flow("192.168.50.10", 32, dst="224.0.0.251"))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 40)
    assert sorted(r["name"] for r in rows(net, "SELECT name FROM net_assets")) == ["192.168.50.10", "192.168.50.5"]
    links = {(r["src"] == "external", r["dst"] == "external") for r in rows(net, "SELECT src,dst FROM net_links")}
    assert (True, False) in links and len(rows(net, "SELECT src FROM net_links")) <= 3


def test_auth_denials_and_traffic_rules_with_cooldown(net, logs):
    iso = lambda s: datetime.fromtimestamp(NOW + s, UTC).isoformat()
    path = logs / "lab.jsonl"
    number = iter(range(10**6))
    auth = lambda s, result: json.dumps(dict(id=f"L{next(number)}", time=iso(s), type="auth", account="demo", result=result)) + "\n"
    fw = lambda s, action, port, size=0: json.dumps(dict(id=f"F{next(number)}", time=iso(s), type="firewall", device="node", src_ip="192.168.50.9",
                                                         dst_port=port, action=action, bytes_sent=size)) + "\n"
    write(path, "".join(auth(i * 10, "failure") for i in range(5)) + auth(55, "success"))
    write(path, "".join(fw(i, "deny", 1000 + i) for i in range(10)))
    add(net, logs, "lab.jsonl", "securitylab")
    net.monitor.tick(NOW + 60)
    assert sorted(set(kinds(net))) == ["auth_failures", "auth_success", "deny_increase", "new_asset"]
    success = json.loads(rows(net, "SELECT detail FROM net_alerts WHERE type='auth_success'")[0]["detail"])
    assert success["evidence_count"] == 6 and "demo" not in success["plain"] and "demo" in success["observed"]
    # The same subject inside the cooldown extends one alert instead of adding rows.
    write(path, "".join(auth(400 + i * 10, "failure") for i in range(5)))
    net.monitor.tick(NOW + 500)
    assert rows(net, "SELECT count FROM net_alerts WHERE type='auth_failures'") == [dict(count=2)]
    write(path, "".join(auth(9000 + i * 10, "failure") for i in range(5)))
    net.monitor.tick(NOW + 9100)
    assert len(rows(net, "SELECT id FROM net_alerts WHERE type='auth_failures'")) == 2
    # Six populated buckets form a baseline. An empty baseline never alerts.
    assert "traffic_increase" not in kinds(net)
    write(path, "".join(fw(20000 + 300 * i, "allow", 443, 1_000_000) for i in range(7)) + fw(20000 + 2100, "allow", 443, 9_000_000))
    net.monitor.tick(NOW + 23000)
    row = rows(net, "SELECT * FROM net_alerts WHERE type='traffic_increase'")
    assert len(row) == 1 and "표본" in json.loads(row[0]["detail"])["observed"]
    net.monitor.tick(NOW + 23005)
    assert rows(net, "SELECT count FROM net_alerts WHERE type='traffic_increase'") == [dict(count=1)]


def test_silence_absence_and_burst(net, logs):
    load(net)
    write(logs / "a.log", '{"ts":%d,"mac":"02:00:00:00:00:10","assigned_addr":"192.168.50.10"}\n' % NOW)
    write(logs / "b.log", flow("192.168.50.5", 0))
    add(net, logs, "a.log", "zeek", name="a", silent=10)
    add(net, logs, "b.log", "zeek", name="b", silent=10**4)
    net.monitor.started = NOW
    net.monitor.tick(NOW)
    net.monitor.tick(NOW + 599)
    assert "collection_stopped" not in kinds(net)
    for extra in (640, 700, 760):
        net.monitor.tick(NOW + extra)
    stopped = rows(net, "SELECT count,detail FROM net_alerts WHERE type='collection_stopped'")
    assert len(stopped) == 1 and stopped[0]["count"] == 1
    # Time while the program was closed is not reported as silence.
    late = NOW + 73 * 3600
    net.monitor.started = late
    write(logs / "b.log", flow("192.168.50.5", 73 * 3600))
    net.monitor.tick(late)
    net.monitor.tick(late + 31)
    assert kinds(net).count("collection_stopped") == 1
    absent = [json.loads(r["detail"]) for r in rows(net, "SELECT detail FROM net_alerts WHERE type='asset_unseen'")]
    assert not absent  # source a, which reported the asset, is itself silent
    write(logs / "a.log", '{"ts":%d,"mac":"02:00:00:00:00:77","assigned_addr":"192.168.50.77"}\n' % (late + 32))
    net.monitor.tick(late + 70)
    net.monitor.tick(late + 110)
    absent = [json.loads(r["detail"]) for r in rows(net, "SELECT detail FROM net_alerts WHERE type='asset_unseen'")]
    assert len(absent) == 1 and "오프라인으로 판정하지" in absent[0]["reason"]
    write(logs / "b.log", "".join(flow(f"10.0.{i // 200}.{i % 200 + 1}", 73 * 3600 + 200) for i in range(60)))
    before = kinds(net).count("new_asset")
    net.monitor.tick(late + 200)
    assert kinds(net).count("new_asset") == before + alerts.BURST + 1


def test_excluded_rows_and_missing_folder(net, logs):
    write(logs / "conn.log", "bad\n" * 9 + flow("192.168.50.5", 0))
    source = add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW)
    assert "data_gap" in kinds(net)
    (logs / "conn.log").unlink()
    logs.rmdir()
    net.monitor.tick(NOW + 5)
    with net.store.read() as db:
        assert "폴더" in next(r for r in views.sources(db, net.monitor) if r["id"] == source)["error"]


# --- projections --------------------------------------------------------------

def test_topology_has_only_recorded_edges(net, logs):
    load(net)
    net.monitor.tick(NOW)
    with net.store.read() as db:
        graph = views.topology(db, net.monitor)
    assert {n["kind"] for n in graph["nodes"]} == {"asset", "local", "gateway"}
    assert [e["basis"] for e in graph["edges"]] == ["이 PC의 기본 게이트웨이 설정"]
    write(logs / "conn.log", flow("192.168.50.20", 1, dst="192.168.50.10") + flow("10.9.9.9", 1))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW + 5)
    with net.store.read() as db:
        graph = views.topology(db, net.monitor)
    assert sorted(e["basis"] for e in graph["edges"]) == ["관측 기록", "관측 기록", "이 PC의 기본 게이트웨이 설정"]
    outside = next(n for n in graph["nodes"] if n["ip"] == ["10.9.9.9"])
    assert outside["group"] is None and outside["fresh"] and not outside["managed"] and outside["alerts"] == 1


def test_traffic_separates_local_and_observed(net, logs):
    values = iter([interface(0, 0), interface(600, 60), interface(1200, 120), interface(1200, 120)])
    net.monitor.traffic.read = lambda: [next(values, interface(1200, 120))]
    write(logs / "conn.log", flow("192.168.50.20", -30, sent=777))
    add(net, logs, "conn.log", "zeek")
    for step in range(4):
        net.monitor.traffic.sample(NOW - 60 + step * 5, step * 5)
    net.monitor.tick(NOW + 1)
    with net.store.read() as db:
        data = views.traffic(db, net.monitor, "1h", now=NOW + 60)
        assert data["local"]["volume"][0]["rx"] == 1200 and data["observed"][0]["sent"] == 777
        assert data["natures"] == ["synthetic"] and data["protocols"] == [dict(name="TCP", events=1)]
        for bad in (("custom", None, None), ("custom", 5, 5), ("custom", 0, 10**9)):
            with pytest.raises(Exception) as error:
                views.traffic(db, net.monitor, *bad)
            assert error.value.status_code == 422
        assert len(views.traffic(db, net.monitor, "24h", now=NOW)["observed"]) <= 61


def test_retention_is_bounded(net, logs):
    write(logs / "conn.log", "".join(flow("192.168.50.20", i) for i in range(300)))
    add(net, logs, "conn.log", "zeek")
    net.monitor.tick(NOW)
    net.store.save_settings({"max_events": 100})
    assert net.store.prune(NOW) == 200
    net.store.prune(NOW + 8 * 86400)
    assert not rows(net, "SELECT id FROM net_events") and rows(net, "SELECT id FROM net_assets")
    assert net.store.usage()["file_bytes"] > 0


def test_migration_from_previous_version(tmp_path):
    path = tmp_path / "history.sqlite3"
    repo = Repository(path)
    repo.save_agent_result("local-user", "before", {"status": "done"})
    with repo._connect() as db:
        db.execute("INSERT INTO log_analyses VALUES ('log_a','local-user','2026','{}')")
        db.execute("INSERT INTO log_findings VALUES ('log_a','alerts',1,'{}')")
        db.execute("INSERT INTO log_notes VALUES ('n','log_a','alerts',1,'2026','{\"memo\":\"기존 메모\"}')")
        assert db.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 5
    for _ in range(2):
        net = Network(Repository(path), read=lambda: [])
        assert rows(net, "SELECT version v FROM schema_version WHERE version>=6 ORDER BY version") == [dict(v=6),dict(v=7)]
        assert "기존 메모" in rows(net, "SELECT answer_json FROM log_notes")[0]["answer_json"]
        assert net.store.repo.agent_results("local-user")[0]["status"] == "done"
    # The previous release opens the upgraded file: every added table is additive.
    assert Repository(path).agent_results("local-user") and "CREATE TABLE IF NOT EXISTS" in SCHEMA


# --- routes and analyst ---------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    token = secrets.token_hex(16)
    with connect(offline_app(tmp_path / "app", token)) as c:
        assert c.get(NET + "/overview").status_code == 401
        login(c, token)
        yield c


def test_routes_auth_sources_and_lifecycle(client, logs):
    write(logs / "conn.log", flow("192.168.50.20", 1))
    body = dict(folder=str(logs), pattern="conn.log", name="연결", kind="zeek", nature="synthetic")
    assert client.post(NET + "/sources", json=body, headers={"X-CSRF-Token": "bad"}).status_code == 403
    assert client.post(NET + "/sources", json=body, headers={"Origin": "http://evil.test"}).status_code == 403
    assert client.post(NET + "/folder", json=dict(folder=str(logs))).json()["files"][0]["name"] == "conn.log"
    for change in (dict(folder="\\\\host\\x"), dict(pattern="*"), dict(kind="shell"), dict(url="http://x")):
        assert client.post(NET + "/sources", json={**body, **change}).status_code == 422
    source = client.post(NET + "/sources", json=body).raise_for_status().json()
    assert client.post(NET + "/sources", json=body).status_code == 409
    url = NET + "/sources/" + source["id"]

    def wait(check):
        for _ in range(100):
            row = client.get(NET + "/sources").json()["items"][0]
            if check(row):
                return row
            time.sleep(.05)
        pytest.fail("monitor did not react")

    wait(lambda row: row["events"] == 1)
    assert client.post(url + "/state", json=dict(state="paused")).json()["state"] == "paused"
    write(logs / "conn.log", flow("192.168.50.20", 2))
    client.app.state.network.monitor.tick()
    assert client.get(NET + "/sources").json()["items"][0]["events"] == 1
    client.post(url + "/state", json=dict(state="running")).raise_for_status()
    wait(lambda row: row["events"] == 2)
    assert client.post(url + "/state", json=dict(state="stopped")).json()["state"] == "stopped"
    assert client.get(NET + "/overview").json()["health"]["running"]
    alert = client.get(NET + "/alerts").json()["items"][0]
    done = client.post(NET + "/alerts/" + alert["id"], json=dict(status="reviewed", note="확인\n완료")).json()
    assert (done["status"], done["note"]) == ("reviewed", "확인\n완료")
    assert client.post(NET + "/settings", json=dict(values=dict(auth_failures=1))).status_code == 422
    assert client.post(NET + "/settings", json=dict(values=dict(auth_failures=7))).json()["auth_failures"] == 7
    assert client.post(url + "/delete", json={}).json()["deleted"] and (logs / "conn.log").exists()


def test_import_preview_commit_and_manual_asset(client):
    body = dict(name="router", format="csv", text=ROUTER, nature="synthetic")
    preview = client.post(NET + "/import/preview", json=body).raise_for_status().json()
    assert preview["result"]["created"] == 2 and preview["mapping"]["host"] == "Host Name"
    assert client.get(NET + "/assets").json()["total"] == 0
    assert client.post(NET + "/import/commit", json=body).status_code == 409
    commit = dict(body, digest=preview["digest"], mapping=preview["mapping"])
    assert client.post(NET + "/import/commit", json=commit).json()["committed"]
    assert client.post(NET + "/import/commit", json=commit).json()["already"]
    unknown = client.post(NET + "/import/preview", json=dict(body, text="a,b\n1,2\n")).json()
    assert unknown["columns"] == ["a", "b"] and unknown["problem"]
    asset = client.post(NET + "/assets", json=dict(name="NAS", ip="192.168.50.40", mac="02:00:00:00:00:40", note="보관")).json()
    assert asset["managed"] and asset["last_seen"] is None
    assert client.post(NET + "/assets", json=dict(name="x", mac="020000000040")).status_code == 409
    assert client.post(NET + "/assets", json=dict(name="x", ip="nope")).status_code == 422
    assert client.post(NET + "/assets/" + asset["id"], json=dict(trusted=True, note="수정")).json()["note"] == "수정"
    assert client.get(NET + "/assets?search=nas").json()["total"] == 1
    assert client.get(NET + "/assets/ast_" + "0" * 16).status_code == 404


QUESTIONS = {
    "현재 내 PC의 네트워크 상태를 알려줘.": "get_local_network_summary",
    "관리 목록에서 새로 관측된 장비가 있어?": "list_managed_assets",
    "평소보다 송신량이 증가했어?": "compare_observation_periods",
    "오늘 발생한 경보를 요약해줘.": "list_monitoring_alerts",
    "현재 수집되지 않는 로그가 있어?": "get_monitor_health",
    "최근 한 시간의 네트워크 상태를 설명해줘.": "get_traffic_summary",
    "방어 관점에서 우선 확인해야 하는 항목은 뭐야?": "list_monitoring_alerts",
    # Suggestions shown on the AI Assistant screen.
    "지금 네트워크 상태를 요약해줘.": "get_monitor_health",
    "최근 1시간 동안 무엇이 변했어?": "compare_observation_periods",
    "새로 관측된 장비가 있어?": "list_managed_assets",
    "평소보다 송신량이 증가한 장비가 있어?": "list_monitoring_alerts",
    "현재 모니터링이 정상적으로 동작하고 있어?": "get_monitor_health",
    "방어 관점에서 우선 확인할 항목을 정리해줘.": "list_monitoring_alerts",
}


def monitored(c, logs):
    now = int(time.time())
    lines = "".join(json.dumps({"ts": now - 60 + i, "mac": f"02:00:00:00:01:{i:02x}", "assigned_addr": f"192.168.50.{60 + i}",
                                "host_name": f"secret-host-{i}"}) + "\n" for i in range(3))
    write(logs / "dhcp.log", lines)
    c.post(NET + "/sources", json=dict(folder=str(logs), pattern="dhcp.log", name="비밀 출처", kind="zeek", nature="synthetic")).raise_for_status()
    c.app.state.network.monitor.tick()
    return c.get(NET + "/alerts").json()["items"][0]["id"]


def test_analyst_routes_and_cites(client, logs):
    alert = monitored(client, logs)
    for question, tool in QUESTIONS.items():
        job = run(client, dict(workspace=True), question)
        names = [step["name"] for step in job["steps"]]
        assert tool in names and set(names) <= set(tools.NAMES), question
        assert job["status"] in ("done", "held") and job["answer"]["selected"] == names
        assert "192.168" not in job["answer"]["text"] and "secret-host" not in job["answer"]["text"]
    job = run(client, dict(workspace=True, monitoring=alert), "이 경보가 발생한 이유를 쉽게 설명해줘.")
    assert job["status"] == "done" and "신규 관측 장비" in job["answer"]["text"] and "합성 자료" in job["answer"]["text"]
    assert job["steps"][0]["refs"][0]["id"] == alert
    # A wider question is not answered from the one alert that is still selected.
    job = run(client, dict(workspace=True, monitoring=alert), "오늘 발생한 경보를 요약해줘.")
    assert "오늘 모니터링 경보 3건" in job["answer"]["text"] and "선택 경보" not in job["answer"]["text"]
    job = run(client, dict(workspace=True, monitoring=alert), "왜 그런지 더 설명해줘.")
    assert "선택 경보" in job["answer"]["text"]


def test_model_receives_only_aggregates(assistant, logs, monkeypatch):  # noqa: F811
    c, _, log = assistant
    alert = monitored(c, logs)
    mode(c)

    def reply(payload):
        if "available" in payload:
            return dict(done=False, tools=["list_monitoring_alerts"], review_after=False)
        return dict(text="등록한 자료에서 처음 관측된 장비입니다. 악성 여부는 알 수 없습니다.", rows=[], format="prose",
                    limitation="합성 자료의 관측 범위에 한정됩니다.", references=payload["references"])

    monkeypatch.setattr("validation.dialogue_double.completion", reply)
    job = run(c, dict(workspace=True, monitoring=alert), "이 경보가 secret-host-1 에서 발생한 이유를 쉽게 설명해줘.", "openai")
    assert job["status"] == "done" and job["answer"]["selected"] == ["list_monitoring_alerts"], job
    sent = json.dumps(log, ensure_ascii=False)
    for private in ("192.168", "secret-host", "02:00:00", "비밀 출처", "dhcp.log", alert, str(logs)):
        assert private not in sent
    assert set(log[0]["available"]) >= set(tools.NAMES)


def test_vm_controller_has_no_monitoring(tmp_path):
    from controller.api import AppSettings, create_app
    app = create_app(settings=AppSettings(database_path=tmp_path / "a.sqlite3", reports_path=tmp_path, session_secret="x" * 32,
                                          access_token="y" * 20, allowed_origins=frozenset({"http://127.0.0.1:8766"})), clients={})
    assert app.state.network is None
    with connect(app) as c:
        login(c, "y" * 20)
        assert c.get("/api/config").json()["offline_logs"]["network"] is False and c.get(NET + "/overview").status_code in (404, 422)
    with sqlite3.connect(tmp_path / "a.sqlite3") as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'net_%'").fetchall()


def test_no_active_network_or_write_calls():
    """The package reads files and OS counters. It has no sockets, processes or file writes."""
    folder = os.path.dirname(collect.__file__)
    for name in os.listdir(folder):
        if name.endswith(".py"):
            text = open(os.path.join(folder, name), encoding="utf-8").read()
            for banned in ("subprocess", "socket.socket", "httpx", "urllib", "os.system", ".unlink", "os.remove", "write_text", "write_bytes", "SetIf"):
                assert banned not in text, (name, banned)
