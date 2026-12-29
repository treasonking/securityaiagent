"""Read-only Windows interface and process counters. No sockets are opened and nothing is configured."""
import ctypes as c
import ipaddress
import os
import socket
import sys

SUPPORTED = sys.platform == "win32"
STATUS = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant", 6: "not_present", 7: "lower_down"}
UNAVAILABLE = "확인 불가"


class SocketAddress(c.Structure):
    _fields_ = [("pointer", c.c_void_p), ("length", c.c_int)]


class Address(c.Structure):
    """Shared prefix of the unicast and gateway list entries."""


Address._fields_ = [("length", c.c_ulong), ("flags", c.c_ulong), ("next", c.POINTER(Address)),
                    ("address", SocketAddress), ("prefix_origin", c.c_int), ("suffix_origin", c.c_int),
                    ("dad_state", c.c_int), ("valid", c.c_ulong), ("preferred", c.c_ulong),
                    ("lease", c.c_ulong), ("prefix", c.c_ubyte)]


class Adapter(c.Structure):
    pass


Adapter._fields_ = [
    ("length", c.c_ulong), ("index", c.c_ulong), ("next", c.POINTER(Adapter)), ("name", c.c_char_p),
    ("unicast", c.POINTER(Address)), ("anycast", c.c_void_p), ("multicast", c.c_void_p), ("dns", c.c_void_p),
    ("suffix", c.c_wchar_p), ("description", c.c_wchar_p), ("friendly", c.c_wchar_p),
    ("mac", c.c_ubyte * 8), ("mac_length", c.c_ulong), ("flags", c.c_ulong), ("mtu", c.c_ulong),
    ("type", c.c_ulong), ("status", c.c_int), ("index6", c.c_ulong), ("zones", c.c_ulong * 16),
    ("prefixes", c.c_void_p), ("tx_speed", c.c_ulonglong), ("rx_speed", c.c_ulonglong),
    ("wins", c.c_void_p), ("gateway", c.POINTER(Address)), ("metric4", c.c_ulong), ("metric6", c.c_ulong),
    ("luid", c.c_ulonglong),
]


class Row(c.Structure):
    """MIB_IF_ROW2 with 64-bit counters."""
    _fields_ = [
        ("luid", c.c_ulonglong), ("index", c.c_ulong), ("guid", c.c_ubyte * 16),
        ("alias", c.c_wchar * 257), ("description", c.c_wchar * 257), ("mac_length", c.c_ulong),
        ("mac", c.c_ubyte * 32), ("permanent_mac", c.c_ubyte * 32), ("mtu", c.c_ulong), ("type", c.c_ulong),
        ("tunnel", c.c_int), ("media", c.c_int), ("physical", c.c_int), ("access", c.c_int),
        ("direction", c.c_int), ("flags", c.c_ubyte), ("status", c.c_int), ("admin", c.c_int),
        ("connected", c.c_int), ("network", c.c_ubyte * 16), ("connection", c.c_int),
        *[(name, c.c_ulonglong) for name in (
            "tx_speed", "rx_speed", "rx_bytes", "rx_unicast", "rx_other", "rx_drops", "rx_errors", "rx_unknown",
            "rx_unicast_bytes", "rx_multicast_bytes", "rx_broadcast_bytes", "tx_bytes", "tx_unicast", "tx_other",
            "tx_drops", "tx_errors", "tx_unicast_bytes", "tx_multicast_bytes", "tx_broadcast_bytes", "queue")],
    ]


class Memory(c.Structure):
    _fields_ = [("size", c.c_ulong), ("faults", c.c_ulong), *[(n, c.c_size_t) for n in (
        "peak", "rss", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "private", "peak_private")]]


COUNTERS = ("rx_bytes", "tx_bytes", "rx_errors", "tx_errors", "rx_drops", "tx_drops")


def _text(address):
    raw = c.string_at(address.pointer, address.length)
    family = int.from_bytes(raw[:2], sys.byteorder)
    if family == socket.AF_INET:
        return str(ipaddress.IPv4Address(raw[4:8]))
    if family == socket.AF_INET6:
        return str(ipaddress.IPv6Address(raw[8:24]))
    return None


def _walk(node):
    while node:
        yield node.contents
        node = node.contents.next


def mac_text(raw):
    return ":".join(f"{b:02x}" for b in raw) if any(raw) else None


def interfaces():
    """One dict per adapter. A counter that cannot be read is None and named in `unavailable`."""
    if not SUPPORTED:
        raise OSError("Windows에서만 지원합니다")
    api = c.WinDLL("iphlpapi")
    size = c.c_ulong(16384)
    for _ in range(4):
        buffer = c.create_string_buffer(size.value)
        # AF_UNSPEC; include gateways, skip anycast, multicast and DNS servers.
        error = api.GetAdaptersAddresses(0, 0x80 | 0x2 | 0x4 | 0x8, None, buffer, c.byref(size))
        if error != 111:
            break
    if error == 232:
        return []
    if error:
        raise OSError(error, "네트워크 인터페이스 정보를 읽을 수 없습니다")
    rows = []
    for item in _walk(c.cast(buffer, c.POINTER(Adapter))):
        if item.type == 24:  # software loopback
            continue
        found = [(_text(a.address), a.prefix) for a in _walk(item.unicast)]
        found = [(ip, prefix) for ip, prefix in found if ip]
        row = dict(id=f"{item.luid:016x}", name=item.friendly or UNAVAILABLE, description=item.description or "",
                   status=STATUS.get(item.status, "unknown"), mac=mac_text(bytes(item.mac[:item.mac_length])),
                   ipv4=[ip for ip, _ in found if "." in ip], ipv6=[ip for ip, _ in found if ":" in ip],
                   networks=[str(ipaddress.ip_network(f"{ip}/{p}", strict=False)) for ip, p in found
                             if "." in ip and 0 < p <= 32],
                   gateways=[ip for ip in (_text(g.address) for g in _walk(item.gateway)) if ip],
                   unavailable=[])
        stats = Row(luid=item.luid)
        if api.GetIfEntry2(c.byref(stats)) == 0:
            row.update({name: getattr(stats, name) for name in COUNTERS})
            row["speed"] = stats.tx_speed if stats.tx_speed < 2**63 else None
        else:
            row.update(dict.fromkeys(COUNTERS), speed=None)
            row["unavailable"] = [*COUNTERS, "speed"]
        rows.append(row)
    return rows


def memory():
    """Resident bytes of this process, or None where the counter is unavailable."""
    if not SUPPORTED:
        return None
    info = Memory(size=c.sizeof(Memory))
    kernel = c.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = c.c_void_p
    call = kernel.K32GetProcessMemoryInfo
    call.argtypes = [c.c_void_p, c.c_void_p, c.c_ulong]
    return info.rss if call(kernel.GetCurrentProcess(), c.byref(info), info.size) else None


def open_shared(path):
    """Read-only handle that never blocks the log writer from renaming or deleting its own file."""
    if not SUPPORTED:
        return open(path, "rb")
    import msvcrt
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = c.c_void_p
    kernel.CreateFileW.argtypes = [c.c_wchar_p, c.c_ulong, c.c_ulong, c.c_void_p, c.c_ulong, c.c_ulong, c.c_void_p]
    # GENERIC_READ, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def is_local(path):
    """Fixed or removable drives only. Network drives could make this process contact another host."""
    drive = os.path.splitdrive(path)[0]
    if not SUPPORTED:
        return True
    return len(drive) == 2 and drive[1] == ":" and c.WinDLL("kernel32").GetDriveTypeW(drive + "\\") in (2, 3, 6)
