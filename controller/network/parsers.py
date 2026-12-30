"""One line of a supported log to one normalized observation. Free text is never retained."""
from dataclasses import dataclass
from datetime import UTC, datetime
import csv
import ipaddress
import re

from offline_detection.records import EPOCH, SECOND, parse_event, parse_object

KINDS = {"securitylab": "SecurityLab JSONL", "winfw": "Windows 방화벽 로그", "auth": "인증 이벤트 내보내기",
         "zeek": "Zeek JSON", "suricata": "Suricata EVE JSON", "dhcp": "DHCP 서버 내보내기"}
TEXT = 120
# Zeek connection states in which the responder answered.
ANSWERED = frozenset({"SF", "S1", "S2", "S3", "RSTO", "RSTR"})


@dataclass(slots=True)
class Event:
    stamp: int
    kind: str
    action: str | None = None
    actor: str | None = None
    src: str | None = None
    dst: str | None = None
    port: int | None = None
    proto: str | None = None
    sent: int | None = None
    received: int | None = None
    mac: str | None = None
    host: str | None = None
    # The responder answered, so the destination was itself observed.
    answered: bool = False
    # A native identifier that must be unique within a source.
    native: str | None = None


def clean(value, limit=TEXT):
    if value is None:
        return None
    text = " ".join(str(value).split())
    if text in ("", "-", "N/A", "null"):
        return None
    if not text.isprintable():
        raise ValueError("표시할 수 없는 문자가 있습니다")
    return text[:limit]


def address(value):
    text = clean(value)
    if text is None:
        return None
    try:
        return str(ipaddress.ip_address(text.partition("%")[0]))
    except ValueError:
        raise ValueError("IP 주소 형식 오류") from None


def mac(value):
    text = clean(value)
    if text is None:
        return None
    digits = re.sub(r"[-:.\s]", "", text).lower()
    if not re.fullmatch("[0-9a-f]{12}", digits):
        raise ValueError("MAC 주소 형식 오류")
    if digits == "0" * 12 or int(digits[1], 16) & 1:
        raise ValueError("장비를 식별할 수 없는 MAC 주소")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def number(value, high=2**63 - 1):
    if value is None or value in ("-", ""):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValueError("숫자 필드 오류") from None
    if isinstance(value, float) and value != result or not 0 <= result <= high:
        raise ValueError("숫자 범위 오류")
    return result


def micros(value):
    """Epoch seconds, or ISO 8601 with a zone. Naive text is the clock of this PC."""
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, (int, float)):
            result = round(value * SECOND)
        else:
            when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
            delta = when.astimezone(UTC) - EPOCH
            result = (delta.days * 86400 + delta.seconds) * SECOND + delta.microseconds
    except (TypeError, ValueError, OverflowError, OSError):
        raise ValueError("시각 형식 오류") from None
    if not 0 <= result < 2**62:
        raise ValueError("시각 범위 오류")
    return result


def securitylab(text, state, line):
    _, native, stamp, action, actor, src, port, size = parse_event(text, line)
    if src is None:
        return Event(stamp, "auth", action, clean(actor), native=native)
    return Event(stamp, "firewall", action, clean(actor), src, None, port, None,
                 size if action == "allow" else None, host=clean(actor), native=native)


def winfw(text, state, line):
    if text.startswith("#"):
        if text.lower().startswith("#fields:"):
            state["header"] = text[8:].split()
        return None
    names = state.get("header")
    if not names:
        raise ValueError("#Fields 머리글이 없습니다")
    row = dict(zip(names, text.split()))
    action = row.get("action", "").upper()
    if action == "INFO-EVENTS-LOST":
        raise ValueError("방화벽이 이벤트 유실을 기록했습니다")
    if action not in ("ALLOW", "DROP") or not {"date", "time", "src-ip", "dst-ip"} <= row.keys():
        raise ValueError("방화벽 필드 또는 동작 오류")
    # `size` is one packet, not a flow total, so it is not counted as traffic.
    return Event(micros(row["date"] + "T" + row["time"]), "firewall", "allow" if action == "ALLOW" else "deny",
                 None, address(row["src-ip"]), address(row["dst-ip"]), number(row.get("dst-port"), 65535) or None,
                 clean(row.get("protocol")))


def table(text, state, required):
    try:
        cells = next(csv.reader([text], strict=True))
    except (csv.Error, StopIteration):
        raise ValueError("CSV 형식 오류") from None
    names = [re.sub(r"[\s_]", "", cell).lower() for cell in cells]
    if any(required <= set(names) for required in required):
        state["header"] = names
        return None
    header = state.get("header")
    if not header:
        return None if state.get("preamble", True) else {}
    if len(cells) > len(header) + 1:
        raise ValueError("열 개수가 머리글과 다릅니다")
    return dict(zip(header, cells))


def auth(text, state, line):
    if text.startswith("{"):
        obj = parse_object(text)
        if "type" in obj:
            return securitylab(text, state, line)
        row = {re.sub(r"[\s_]", "", key).lower(): value for key, value in obj.items()}
    elif text.startswith("#TYPE"):
        return None
    else:
        row = table(text, state, [{"timecreated", "id"}, {"timecreated", "eventid"}, {"time", "account", "result"}])
        if row is None:
            if state.get("header") is None:
                raise ValueError("인증 이벤트 머리글이 없습니다")
            return None
    code = str(row.get("eventid", row.get("id", "")))
    result = {"4624": "success", "4625": "failure"}.get(code, row.get("result"))
    if result not in ("success", "failure"):
        if code.isdecimal():
            return None
        raise ValueError("인증 결과를 확인할 수 없습니다")
    account = clean(row.get("targetusername") or row.get("account"))
    if not account:
        raise ValueError("계정 필드 누락")
    record = clean(row.get("recordid"))
    remote = row.get("ipaddress")
    return Event(micros(row.get("timecreated", row.get("time"))), "auth", result, account, address(remote),
                 host=clean(row.get("workstationname")), native="record:" + record if record else None)


def zeek(text, state, line):
    row = parse_object(text)
    if "ts" not in row:
        raise ValueError("ts 누락")
    stamp = micros(row["ts"])
    if "conn_state" in row:
        answered = row["conn_state"] in ANSWERED
        return Event(stamp, "flow", "allow" if answered else "unanswered", None, address(row.get("id.orig_h")),
                     address(row.get("id.resp_h")), number(row.get("id.resp_p"), 65535) or None,
                     clean(row.get("proto")), number(row.get("orig_bytes")), number(row.get("resp_bytes")),
                     answered=answered)
    if "mac" in row and ("assigned_addr" in row or "client_addr" in row):
        return Event(stamp, "dhcp", None, None, address(row.get("assigned_addr") or row.get("client_addr")),
                     mac=mac(row["mac"]), host=clean(row.get("host_name")))
    return None


def suricata(text, state, line):
    row = parse_object(text)
    kind = row.get("event_type")
    if not isinstance(kind, str):
        raise ValueError("event_type 누락")
    if kind not in ("flow", "alert", "dhcp"):
        return None
    stamp = micros(row.get("timestamp"))
    detail = row.get(kind)
    if not isinstance(detail, dict):
        raise ValueError(kind + " 필드 누락")
    if kind == "dhcp":
        client = mac(detail.get("client_mac"))
        assigned = address(detail.get("assigned_ip"))
        if not client or not assigned or assigned == "0.0.0.0":
            return None
        return Event(stamp, "dhcp", None, None, assigned, mac=client, host=clean(detail.get("hostname")))
    event = Event(stamp, kind if kind == "flow" else "ids", None, None, address(row.get("src_ip")),
                  address(row.get("dest_ip")), number(row.get("dest_port"), 65535) or None, clean(row.get("proto")))
    if kind == "alert":
        event.action = "deny" if detail.get("action") == "blocked" else "ids"
        return event
    event.sent, event.received = number(detail.get("bytes_toserver")), number(detail.get("bytes_toclient"))
    event.answered = bool(number(detail.get("pkts_toclient")))
    event.action = "allow" if event.answered else "unanswered"
    return event


IP_NAMES = ("ipaddress", "ip", "address", "ipaddr", "leasedip")
MAC_NAMES = ("macaddress", "mac", "clientid", "physicaladdress", "hardwareaddress", "clientmac")
HOST_NAMES = ("hostname", "host", "clientname", "devicename", "name")


def dhcp(text, state, line):
    if text.startswith("#TYPE"):
        return None
    row = table(text, state, [{ip, name} for ip in IP_NAMES for name in MAC_NAMES])
    if row is None:
        return None

    def first(names):
        return next((row[n] for n in names if row.get(n)), None)

    if {"id", "date", "time"} <= row.keys():
        # DhcpSrvLog: only new and renewed leases show a device.
        if row["id"].lstrip("0") not in ("10", "11"):
            return None
        try:
            stamp = micros(datetime.strptime(row["date"] + " " + row["time"], "%m/%d/%y %H:%M:%S"))
        except ValueError:
            raise ValueError("시각 형식 오류") from None
    else:
        stamp = state["mtime"]
    event = Event(stamp, "dhcp", None, None, address(first(IP_NAMES)), mac=mac(first(MAC_NAMES)),
                  host=clean(first(HOST_NAMES)))
    if not event.src and not event.mac:
        raise ValueError("IP와 MAC이 모두 없습니다")
    return event


PARSERS = dict(securitylab=securitylab, winfw=winfw, auth=auth, zeek=zeek, suricata=suricata, dhcp=dhcp)


def parse(kind, text, state, line):
    """An Event, None for a header or unrelated record type, or ValueError with a field-free reason."""
    try:
        return PARSERS[kind](text, state, line)
    except (AttributeError, KeyError, OverflowError, TypeError):
        # A field of an unexpected type excludes its own line. It must never stop the file.
        raise ValueError("필드 형식 오류") from None
