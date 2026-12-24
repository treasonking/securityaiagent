"""Local JSONL parsing, duplicate handling and rule settings."""

import json
import re
import sqlite3
from datetime import UTC, datetime
from functools import lru_cache
from ipaddress import ip_address
from itertools import chain, islice
from pathlib import Path


EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
SECOND = 1_000_000
RULE_FIELDS = {
    "denied_ports": {"window_seconds", "min_distinct_ports"},
    "login_after_failures": {"window_seconds", "min_failures", "success_within_seconds"},
    "outbound_spike": {"bucket_seconds", "history_buckets", "min_samples", "multiplier", "min_bytes"},
}
TIME_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def unique_object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("중복 JSON 키")
    return result


def invalid_constant(_value: str):
    raise ValueError("JSON에 유한한 숫자가 필요합니다")


DECODER = json.JSONDecoder(object_pairs_hook=unique_object, parse_constant=invalid_constant)


def parse_object(text: str) -> dict:
    try:
        obj = DECODER.decode(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 구문 오류 (열 {exc.colno})") from exc
    except RecursionError as exc:
        raise ValueError("JSON 중첩 한도 초과") from exc
    if not isinstance(obj, dict):
        raise ValueError("JSON 객체가 필요합니다")
    return obj


def read_config(path: Path) -> dict:
    config = parse_object(path.read_text(encoding="utf-8-sig"))
    if config.keys() != RULE_FIELDS.keys():
        raise ValueError("설정에는 세 규칙의 이름이 정확히 필요합니다")
    for rule, keys in RULE_FIELDS.items():
        settings = config[rule]
        if not isinstance(settings, dict) or settings.keys() != keys:
            raise ValueError(f"{rule} 설정 항목을 확인하세요")
        for key, value in settings.items():
            if key == "multiplier":
                if type(value) not in (int, float) or not (1 < value < float("inf")):
                    raise ValueError("multiplier는 1보다 큰 유한한 수여야 합니다")
            elif type(value) is not int or not 1 <= value <= 2**63 - 1:
                raise ValueError(f"{rule}.{key}에 양의 정수가 필요합니다")
    if config["denied_ports"]["min_distinct_ports"] > 65535:
        raise ValueError("min_distinct_ports가 가능한 포트 수를 초과합니다")
    auth = config["login_after_failures"]
    if auth["success_within_seconds"] > auth["window_seconds"]:
        raise ValueError("success_within_seconds가 window_seconds보다 큽니다")
    baseline = config["outbound_spike"]
    if baseline["min_samples"] > baseline["history_buckets"]:
        raise ValueError("min_samples가 history_buckets보다 큽니다")
    return config


def label(obj: dict, key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"{key} 누락 또는 유효하지 않은 문자열")
    return value


@lru_cache(maxsize=1024)
def canonical_ip(source: str) -> str:
    try:
        return str(ip_address(source))
    except ValueError as exc:
        raise ValueError("src_ip 주소 오류") from exc


def parse_event(text: str, line: int) -> tuple:
    """Return the validated SQLite row. Keep UTC microseconds exact, even before 1970."""
    obj = parse_object(text)
    event_id = label(obj, "id")
    stamp = label(obj, "time")
    if not TIME_PATTERN.fullmatch(stamp):
        raise ValueError("time에 시간대가 있는 ISO 8601 시각이 필요합니다")
    try:
        delta = datetime.fromisoformat(stamp).astimezone(UTC) - EPOCH
    except (ValueError, OverflowError) as exc:
        raise ValueError("time의 날짜 또는 시각 오류") from exc

    micros = (delta.days * 86400 + delta.seconds) * SECOND + delta.microseconds
    if obj.get("type") == "auth":
        if obj.get("result") not in ("failure", "success"):
            raise ValueError("result는 failure 또는 success여야 합니다")
        return line, event_id, micros, obj["result"], label(obj, "account"), None, None, None
    if obj.get("type") != "firewall":
        raise ValueError("type은 firewall 또는 auth여야 합니다")

    source = canonical_ip(label(obj, "src_ip"))
    port = obj.get("dst_port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("dst_port는 1~65535 정수여야 합니다")
    if obj.get("action") not in ("allow", "deny"):
        raise ValueError("action은 allow 또는 deny여야 합니다")
    size = obj.get("bytes_sent")
    if type(size) is not int or not 0 <= size < 2**63:
        raise ValueError("bytes_sent는 0 이상의 64비트 부호 있는 정수여야 합니다")
    return line, event_id, micros, obj["action"], label(obj, "device"), source, port, size


def _parse_rows(source: Path, db: sqlite3.Connection):
    with source.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            try:
                yield parse_event(raw.decode("utf-8-sig" if line == 1 else "utf-8"), line)
            except UnicodeDecodeError:
                db.execute("INSERT INTO errors VALUES (?, ?)", (line, "UTF-8 인코딩 오류"))
            except ValueError as exc:
                db.execute("INSERT INTO errors VALUES (?, ?)", (line, str(exc)))


def _duplicates(db: sqlite3.Connection):
    """Compare normalized records in physical line order, even for late conflicts."""
    repeated = db.execute("SELECT id FROM events GROUP BY id HAVING count(*) > 1")
    for (event_id,) in repeated:
        versions = db.execute(
            "SELECT line, stamp, action, actor, ip, port, size FROM events WHERE id=? ORDER BY line",
            (event_id,),
        )
        original = next(versions)
        conflict = False
        for row in versions:
            if not conflict and row[1:] == original[1:]:
                yield row[0], f"중복 ID (최초 {original[0]}행)"
            else:
                if not conflict:
                    yield original[0], "서로 다른 내용의 중복 ID"
                    conflict = True
                yield row[0], "서로 다른 내용의 중복 ID"


def index_events(source: Path, db: sqlite3.Connection) -> None:
    # Build the ID index in bulk. No rule runs until every conflicting ID is removed.
    db.execute("CREATE TABLE errors (line INTEGER PRIMARY KEY, reason TEXT)")
    db.execute("""CREATE TABLE events (
        line INTEGER PRIMARY KEY, id TEXT, stamp INTEGER, action TEXT, actor TEXT,
        ip TEXT, port INTEGER, size INTEGER
    )""")
    # Amortize Python/SQLite calls. 800 parameters fit even the old 999 limit.
    rows = _parse_rows(source, db)
    values = "(?, ?, ?, ?, ?, ?, ?, ?)"
    insert = "INSERT INTO events VALUES " + ", ".join([values] * 100)
    while batch := list(islice(rows, 100)):
        if len(batch) < 100:
            db.executemany("INSERT INTO events VALUES " + values, batch)
            break
        db.execute(insert, tuple(chain.from_iterable(batch)))
    try:
        # A successful bulk uniqueness check needs no second GROUP BY scan.
        db.execute("CREATE UNIQUE INDEX event_ids ON events(id)")
    except sqlite3.IntegrityError:
        db.execute("CREATE INDEX event_ids ON events(id)")
        db.executemany("INSERT INTO errors VALUES (?, ?)", _duplicates(db))
    db.execute("DROP INDEX event_ids")
    db.execute("DELETE FROM events WHERE line IN (SELECT line FROM errors)")


def denials(db: sqlite3.Connection) -> sqlite3.Cursor:
    return db.execute("""SELECT ip, stamp, id, port FROM events
                         WHERE action = 'deny' ORDER BY ip, stamp, id""")


def logins(db: sqlite3.Connection) -> sqlite3.Cursor:
    # Simultaneous successes precede failures, then IDs break ties.
    return db.execute("""SELECT actor, stamp, id, action = 'failure' AS failed FROM events
                         WHERE action IN ('success', 'failure')
                         ORDER BY actor, stamp, failed, id""")


def sends(db: sqlite3.Connection) -> sqlite3.Cursor:
    return db.execute("""SELECT actor, stamp, id, size FROM events
                         WHERE action = 'allow' ORDER BY actor, stamp, id""")
