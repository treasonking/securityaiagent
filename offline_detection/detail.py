"""Human-readable, read-only review of the values stored by the CLI."""

import json

from .report_reader import Preview, select


RULES = {
    "denied_ports": ("다중 포트 연결 거절", "출발지 IP", "src_ip"),
    "login_after_failures": ("반복 인증 실패 후 로그인 성공", "계정", "account"),
    "outbound_spike": ("장비 송신량 증가", "장비", "device"),
}


def _preview(values):
    if not isinstance(values, Preview):
        raise ValueError("보고서의 목록 필드가 잘못되었습니다")
    text = json.dumps(values.first, ensure_ascii=False)
    omitted = values.count - len(values.first)
    return text + (f" … 나머지 {omitted:,}개 생략" if omitted else "")


def _explain(rule, observed, criteria, held):
    o, c = observed, criteria
    if held and rule != "outbound_spike":
        raise ValueError("지원하지 않는 보류 규칙입니다")
    if rule == "denied_ports":
        return (
            f"거절 {o['denials']}건, 포트 {o['distinct_ports']}종 {_preview(o['ports'])}",
            f"{c['window_seconds']}초 이내 서로 다른 포트 {c['min_distinct_ports']}종 이상",
            "같은 출발지에서 거절된 포트 종류 수가 시간 창 안에 기준에 도달했습니다.",
        )
    if rule == "login_after_failures":
        return (
            f"인증 실패 {o['failures']}회, 마지막 실패 {o['seconds_since_last_failure']}초 후 성공",
            f"{c['window_seconds']}초 안에 {c['min_failures']}회 이상 실패, "
            f"마지막 실패 후 {c['success_within_seconds']}초 이내 성공",
            "같은 계정의 실패 횟수와 성공까지의 간격이 모두 기준을 충족했습니다.",
        )

    details = (f"현재 {o['current_bytes']:,}바이트, 과거 {o['baseline_samples']}개 구간 "
               f"{_preview(o['baseline_bytes'])}바이트")
    limits = (f"{c['bucket_seconds']}초 단위, 직전 {c['history_buckets']}개 구간 중 "
              f"표본 {c['min_samples']}개 이상, 평균의 {c['multiplier']}배 이상이면서 "
              f"{c['min_bytes']}바이트 이상")
    if held:
        reason = (f"기준선 표본 부족으로 판정 보류. 필요한 {c['min_samples']}개 중 "
                  f"{o['baseline_samples']}개만 관측했습니다.")
    else:
        details += f", 과거 평균 {o['mean_bytes']:,}바이트"
        reason = (f"현재 송신량이 과거 평균과 최소 전송량으로 계산한 "
                  f"기준 {o['threshold_bytes']:,}바이트에 도달하거나 초과했습니다.")
    return details, limits, reason


def _format(row, held, number):
    try:
        rule = row["rule_id"]
        title, kind, key = RULES[rule]
        observed = row["observed"]
        ids = row["event_ids"]
        if not isinstance(ids, Preview) or not ids.count:
            raise ValueError("근거 이벤트 ID가 없습니다")
        values, limits, reason = _explain(rule, observed, row["criteria"], held)
        lines = [
            f"{'판정 보류' if held else '경보'} {number}번 · {title} ({rule})",
            f"대상 · {kind} {observed[key]}",
            f"관측 시간 · {row['start']} ~ {row['end']}",
            f"관측값 · {values}",
            f"설정 임계값 · {limits}",
            f"판정 이유 · {reason}",
            f"근거 이벤트 ID · 총 {ids.count:,}개 · {_preview(ids)}",
        ]
        if rule == "outbound_spike":
            lines.insert(3, f"현재 구간 관측 · {observed['current_first_at']} ~ {observed['current_last_at']}")
        if not all(line.isprintable() for line in lines):
            raise ValueError("보고서에 표시할 수 없는 문자가 있습니다")
        return "\n".join(lines)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("규칙 또는 보고서의 필수 항목을 확인하세요") from exc


def review(path, alert=None, deferred=None):
    held = deferred is not None
    number = deferred if held else alert
    if number is not None and number <= 0:
        raise ValueError("선택 번호는 1부터 시작합니다")
    section = "deferred" if held else "alerts"
    with path.open(encoding="utf-8-sig") as stream:
        row, counts = select(stream, section, number or 1)
    if row is not None:
        return _format(row, held, number or 1)
    if counts[section]:
        kind = "보류" if held else "경보"
        raise ValueError(f"{kind} {number}번이 없습니다. 1~{counts[section]} 사이에서 선택하세요")
    if held:
        raise ValueError("이 보고서에는 판정 보류 항목이 없습니다")
    message = "저장된 경보가 없습니다."
    if counts["deferred"]:
        message += (f" 기준선 표본 부족으로 판정 보류 {counts['deferred']}건이 있습니다. "
                    "--deferred 1로 첫 항목을 확인하세요.")
    else:
        message += " 판정 보류도 없습니다."
    if counts.get("errors"):
        message += f" 분석에서 제외한 {counts['errors']}행은 보고서의 errors에서 확인하세요."
    if alert is not None:
        raise ValueError(message)
    return message
