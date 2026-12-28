"""Trusted release evidence only. Missing results and changed case counts fail closed."""
import json
from pathlib import Path

LABELS = {
    "admin": "관리자 계정의 일반 검사 등록 제한",
    "user": "일반 계정·리소스 범위 외 요청 거절",
    "mask": "질문 개인정보 가림",
    "logs": "저장 메시지의 토큰·비밀값 제거",
    "preserve": "증거 누락 시 다운로드 거절·원본 보존",
    "report": "보고서 식별 정보 제거",
    "model": "모델 전송 전 정제",
}


def compare(before, after):
    rows = []
    for key, label in LABELS.items():
        def result(data):
            pair = data.get(key) if isinstance(data, dict) else None
            if (isinstance(pair, list) and len(pair) == 2 and pair[0] in ("PASS", "FAIL")
                    and type(pair[1]) is int and 0 < pair[1] < 10000):
                return pair
            return "INCONCLUSIVE", 0

        a, n = result(before)
        b, m = result(after)
        change = ("INCONCLUSIVE" if not n or n != m else "UNCHANGED" if a == b
                  else "RESOLVED" if b == "PASS" else "REGRESSION")
        rows.append(dict(key=key, label=label, before=a, after=b, previous=n, cases=m, change=change))
    return rows


def snapshot():
    try:
        data = json.loads(Path(__file__).with_name("control_results.json").read_text("utf-8"))
        return compare(data["before"], data["after"])
    except (OSError, KeyError, ValueError, TypeError):
        return compare({}, {})
