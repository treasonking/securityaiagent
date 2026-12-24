"""Recover minute boundaries for the pinned CTU logs from local header metadata."""

import struct
import zipfile
from bisect import bisect_left
from collections import Counter, defaultdict

from .public_logs import Sample, timestamp


def packet_index(stream, wanted):
    # Classic little-endian, microsecond Ethernet PCAP. No extraction, sockets or payload decoding.
    magic, major, minor, _, _, _, link = struct.unpack("<IHHIIII", stream.read(24))
    if (magic, major, minor, link) != (0xA1B2C3D4, 2, 4, 1):
        raise ValueError("지원하지 않는 CTU 캡처 형식")
    index = defaultdict(list)
    while header := stream.read(16):
        sec, micros, captured, _ = struct.unpack("<IIII", header)
        frame = stream.read(captured)
        if len(frame) != captured:
            raise ValueError("잘린 캡처")
        if frame[12:14] == b"\x08\x00":
            src, dst, proto = frame[26:30], frame[30:34], frame[23]
            size = int.from_bytes(frame[16:18], "big")
            offset = 14 + (frame[14] & 15) * 4
        elif frame[12:14] == b"\x86\xdd":
            src, dst, proto = frame[22:38], frame[38:54], frame[20]
            size = 40 + int.from_bytes(frame[18:20], "big")
            offset = 54
        else:
            continue
        if proto not in (6, 17):
            continue
        sport, dport = struct.unpack_from("!HH", frame, offset)
        key = src, dst, sport, dport, proto
        if key in wanted:
            index[key].append((sec * 1_000_000 + micros, size))
    for rows in index.values():
        rows.sort(key=lambda row: row[0])  # keep file order on ties
    return index


def split_packets(sample, index):
    result = Sample()
    used = set()
    for event in sample.events:
        if event["action"] != "allow":
            continue
        eid = event["id"]
        key, start, count = sample.connections[eid]
        rows = index.get(key, [])
        i = bisect_left(rows, (start,))
        packets = rows[i:i + count]
        if (not packets or packets[0][0] != start or len(packets) != count
                or sum(size for _, size in packets) != event["bytes_sent"]):
            raise ValueError("Zeek 시작 시각·송신 패킷 수·바이트 불일치")
        for offset, (micros, size) in enumerate(packets):
            position = key, i + offset
            if position in used:
                raise ValueError("패킷 중복 연결")
            used.add(position)
            part = f"{eid}-{offset:06d}"
            result.events.append({**event, "id": part, "time": timestamp(micros), "bytes_sent": size})
            result.labels[part] = sample.labels[eid]
        result.counts.update(flows=1, packets=count, ip_bytes=event["bytes_sent"])
    return result


def by_packet(folder, name, sample):
    wanted = {key for key, _, _ in sample.connections.values()}
    with zipfile.ZipFile(folder / "pcap.zip") as archive:
        with archive.open(f"pcap/ctu-idseval-6-{name}.pcap") as stream:
            return split_packets(sample, packet_index(stream, wanted))


def timing_errors(reference, estimates):
    """Compare only decisions made in the same device-minute. Account for every other key."""
    counts = Counter(tp=0, fp=0, fn=0, tn=0)
    for key in reference.keys() | estimates.keys():
        truth = reference.get(key, "absent")
        guess = estimates.get(key, "absent")
        if {truth, guess} <= {"alert", "quiet"}:
            counts[("t" if truth == guess else "f") + ("p" if guess == "alert" else "n")] += 1
        else:
            counts[f"reference_{truth}_estimate_{guess}"] += 1
    return dict(counts)
