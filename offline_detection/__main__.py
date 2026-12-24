"""Analyze local firewall and authentication JSONL without network access."""

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import indent

from .detail import review
from .engine import Report, open_report


def local_path(path: Path) -> Path:
    if str(path).startswith(("\\\\", "//")) or (os.name == "nt" and path.is_reserved()):
        raise ValueError("로컬 파일 경로를 지정하세요")
    return path.resolve()


def write_item(stream, value, pad="    "):
    """Stream oversized ID arrays without joining a full alert into a string."""
    child = pad + "  "
    if isinstance(value, Iterator):
        stream.write("[")
        for index, event_id in enumerate(value):
            stream.write((",\n" if index else "\n") + child)
            stream.write(json.dumps(event_id, ensure_ascii=False))
        stream.write("\n" + pad + "]")
    elif isinstance(value, dict):
        stream.write("{")
        for index, key in enumerate(sorted(value)):
            stream.write((",\n" if index else "\n") + child)
            stream.write(json.dumps(key, ensure_ascii=False) + ": ")
            write_item(stream, value[key], child)
        stream.write("\n" + pad + "}")
    else:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2).replace("\n", "\n" + pad))


def save_report(report: Report, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish a complete report in one replacement, even on repeated runs.
    stream = NamedTemporaryFile(
        dir=output.parent, delete=False, mode="w", encoding="utf-8",
        newline="\n", prefix=".offline-", suffix=".tmp",
    )
    temporary = Path(stream.name)
    try:
        with stream:
            # Match the previous sorted, two-space JSON layout one row at a time.
            stream.write("{\n")
            for section in ("alerts", "deferred", "errors"):
                stream.write(f'  "{section}": [')
                first = True
                for item in report.rows(section, stream_ids=True):
                    stream.write("\n" if first else ",\n")
                    if isinstance(item.get("event_ids"), Iterator):
                        stream.write("    ")
                        write_item(stream, item)
                    else:
                        stream.write(indent(json.dumps(item, ensure_ascii=False, indent=2, sort_keys=True), "    "))
                    first = False
                if not first:
                    stream.write("\n  ")
                stream.write("],\n")
            summary = json.dumps(report.summary, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write('  "summary": ' + indent(summary, "  ").lstrip() + "\n}\n")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def selection(text):
    if not text.isascii() or not text.isdecimal() or len(text) > 18 or int(text) < 1:
        raise argparse.ArgumentTypeError("선택 번호는 1부터 시작하는 정수입니다")
    return int(text)


def main() -> int:
    parser = argparse.ArgumentParser(description="합성 방화벽·웹 인증 로그 분석 및 저장 결과 조회")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--input", type=Path, help="분석할 UTF-8 JSONL 이벤트")
    mode.add_argument("--report", type=Path, help="조회할 저장 보고서 (기본 첫 경보)")
    parser.add_argument("--config", type=Path, help="분석에 쓸 규칙 JSON 파일")
    parser.add_argument("--output", type=Path, help="분석 결과를 저장할 JSON 보고서")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--alert", type=selection, metavar="N", help="저장된 경보 번호 (1부터)")
    choice.add_argument("--deferred", type=selection, metavar="N", help="판정 보류 번호 (1부터)")
    args = parser.parse_args()
    if args.report is not None:
        if args.output is not None or args.config is not None:
            parser.error("조회에는 --output 또는 --config를 사용할 수 없습니다")
        try:
            print(review(local_path(args.report), args.alert, args.deferred))
        except (ValueError, OSError) as exc:
            print(f"조회 오류 · {exc}", file=sys.stderr)
            return 2
        return 0
    if args.alert is not None or args.deferred is not None:
        parser.error("--alert와 --deferred는 --report와 함께 사용하세요")
    if args.output is None:
        parser.error("분석 결과를 저장할 --output을 지정하세요")
    try:
        source = local_path(args.input)
        config = local_path(args.config or Path(__file__).with_name("rules.json"))
        output = local_path(args.output)
        if output in (source, config) or (output.exists() and
                                         (output.samefile(source) or output.samefile(config))):
            raise ValueError("보고서 경로가 입력 또는 설정 파일과 같습니다")
        with open_report(source, config) as report:
            save_report(report, output)
            summary = report.summary
            for error in report.rows("errors"):
                print(f"{error['line']}행 제외 · {error['reason']}", file=sys.stderr)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"분석 오류 · {exc}", file=sys.stderr)
        return 2

    print(f"입력 {summary['total_lines']}행 · 분석 {summary['accepted']}행 · 제외 {summary['excluded']}행")
    print(f"경보 {summary['alerts']}건 · 판정 보류 {summary['deferred']}건")
    for rule, count in summary["alerts_by_rule"].items():
        print(f"  {rule}  {count}건")
    print(f"보고서 · {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
