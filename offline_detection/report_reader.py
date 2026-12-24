"""Read one saved finding without loading entire reports or large ID arrays."""

import re
from dataclasses import dataclass
from json import JSONDecodeError

from .records import DECODER


PREVIEW = 20
_CHUNK = 64 * 1024
_SPACE = re.compile(r"[ \t\r\n]*")


@dataclass
class Preview:
    first: list
    count: int


class _ReportReader:
    """Walk JSON containers incrementally. Let the stdlib decode scalar tokens."""

    def __init__(self, stream):
        self.stream = stream
        self.buffer = ""
        self.pos = 0
        self.eof = False

    def refill(self):
        part = self.stream.read(_CHUNK)
        self.buffer = self.buffer[self.pos:] + part
        self.pos = 0
        self.eof = not part

    def peek(self):
        while True:
            self.pos = _SPACE.match(self.buffer, self.pos).end()
            if self.pos < len(self.buffer):
                return self.buffer[self.pos]
            if self.eof:
                return ""
            self.refill()

    def expect(self, token):
        if self.peek() != token:
            raise ValueError("보고서의 JSON 구조가 잘못되었거나 파일이 잘렸습니다")
        self.pos += 1

    def scalar(self):
        if self.peek() in ("", "{", "["):
            raise ValueError("보고서의 필드 형식이 잘못되었습니다")
        while True:
            try:
                value, end = DECODER.raw_decode(self.buffer, self.pos)
            except JSONDecodeError as exc:
                if self.eof:
                    raise ValueError("보고서의 JSON 값을 읽을 수 없습니다") from exc
            else:
                # A number can end mid-token, including just before . or e.
                if self.eof or (end < len(self.buffer) and self.buffer[end] not in ".eE"):
                    self.pos = end
                    return value
            self.refill()

    def entries(self):
        self.expect("[")
        if self.peek() != "]":
            index = 1
            while True:
                yield index
                if self.peek() == "]":
                    break
                self.expect(",")
                index += 1
        self.expect("]")

    def fields(self):
        self.expect("{")
        seen = set()
        if self.peek() != "}":
            while True:
                key = self.scalar()
                if not isinstance(key, str) or key in seen:
                    raise ValueError("보고서 키가 중복되었거나 잘못되었습니다")
                seen.add(key)
                self.expect(":")
                yield key
                if self.peek() == "}":
                    break
                self.expect(",")
        self.expect("}")

    def record(self, depth=0):
        if depth > 3:
            raise ValueError("지원하지 않는 보고서 중첩 구조입니다")
        row = {}
        for key in self.fields():
            if self.peek() == "{":
                row[key] = self.record(depth + 1)
            elif self.peek() == "[":
                # Evidence, current IDs, ports and baseline samples are flat arrays.
                first = []
                count = 0
                for count in self.entries():
                    value = self.scalar()
                    if key in ("event_ids", "current_event_ids") and (
                            not isinstance(value, str) or not value or not value.isprintable()):
                        raise ValueError("보고서의 근거 ID가 잘못되었습니다")
                    if count <= PREVIEW:
                        first.append(value)
                row[key] = Preview(first, count)
            else:
                row[key] = self.scalar()
        return row


def select(stream, section, number):
    """Return the chosen record and measured section sizes, independent of key order."""
    reader = _ReportReader(stream)
    selected = None
    counts = {}
    summary = None
    for name in reader.fields():
        if name == "summary":
            summary = reader.record()
        elif name in ("alerts", "deferred", "errors"):
            counts[name] = 0
            for index in reader.entries():
                row = reader.record()
                counts[name] = index
                if name == section and index == number:
                    selected = row
        else:
            raise ValueError("지원하지 않는 보고서 항목입니다")
    if reader.peek() or "alerts" not in counts:
        raise ValueError("올바른 오프라인 탐지 보고서가 아닙니다")
    counts.setdefault("deferred", 0)
    if summary is not None:
        for name in ("alerts", "deferred"):
            if name in summary and summary[name] != counts[name]:
                raise ValueError("보고서 요약과 실제 항목 수가 다릅니다")
    return selected, counts
