"""A sentence cites one already accepted fact. Never accept an arbitrary predicate.

The writer chooses the topic, explanation, connective, vocabulary and register.
The server verifies these choices against the topic and the measured relation.
No log strings or operator-provided identifiers are part of this grammar.
"""
import re


# A term may only be explained with a meaning from its own domain.
DEFINITIONS = {
    "events": ("로그", ("컴퓨터가 남긴 활동 기록", "프로그램이나 장비가 남긴 기록")),
    "failures": ("인증 실패", ("로그인 확인을 통과하지 못한 기록", "본인 확인을 마치지 못한 시도")),
    "failure_share": ("실패 비중", ("전체 로그에서 인증 실패가 차지하는 비율", "인증 실패 건수를 전체 로그 수로 나눈 비율")),
    "alerts": ("경보", ("다시 살펴볼 필요가 있다는 신호", "검토가 필요한 활동을 알리는 신호")),
    "high": ("중요도", ("어떤 경보를 먼저 검토할지 정하는 기준", "검토 순서를 정할 때 쓰는 기준")),
    "incidents": ("사건", ("관련 기록을 묶어 검토하는 단위",)),
    "evidence": ("근거", ("판단을 뒷받침하는 기록",)),
    "links": ("연결 사건", ("검토자가 서로 관련 있다고 표시한 사건",)),
    "gaps": ("수집 공백", ("기록이 들어왔는지 확인하기 어려운 시간",)),
    "exclusions": ("제외 행", ("분석에 사용하지 않은 기록",)),
    "tx": ("송신량", ("장비에서 보낸 데이터의 양",)),
    "rx": ("수신량", ("장비에서 받은 데이터의 양",)),
    "devices": ("첫 관측", ("이 장비의 기록을 처음 받은 시점",)),
}

# Scope-bounded unknowns, not statements about the actual operator or device.
UNKNOWN = {
    "auth": ("누가 로그인을 시도했는지", "계정 주인이 직접 시도했는지", "왜 인증에 실패했는지"),
    "logs": ("누가 접속했는지", "기록 밖에서 어떤 일이 있었는지"),
    "alerts": ("실제 피해가 있었는지", "경보가 같은 원인으로 발생했는지"),
    "cases": ("사건들의 원인이 같은지", "실제 피해가 있었는지"),
    "case": ("누가 접속했는지", "실제 피해가 있었는지"),
    "collection": ("기록이 빠짐없이 들어왔는지", "수집이 계속 이어졌는지"),
    "interface": ("어떤 프로그램이 데이터를 보냈는지",),
    "assets": ("장비가 새로 설치됐는지",),
}

CHECKS = {
    "auth": ("로그인 시각", "본인 활동 기록", "인증 결과", "세션 종료 시각", "로그인 기록"),
    "alerts": ("경보 시각", "원본 로그", "경보 유형", "담당자의 검토 기록"),
    "cases": ("사건 등록 시각", "근거 기록", "처리 이력"),
    "case": ("등록 당시 근거", "원래 경보", "변경 이력"),
    "logs": ("원본 로그", "수집 시간", "제외된 기록"),
    "collection": ("마지막 수신 시각", "출처별 기록", "누락 구간"),
    "interface": ("관측 시간", "백업 일정", "송신 기록"),
    "assets": ("장비 등록 기록", "담당자의 작업 일정"),
}


def glossary(text):
    """Retain only known words actually shown, never previous prose or identifiers."""
    return [key for key, (term, _) in DEFINITIONS.items() if (re.search(r"로그(?!인)", text) if term == "로그" else term in text)]


def alternatives(terms):
    return "(?:" + "|".join(map(re.escape, terms)) + ")"


def relation(fact):
    """The direction and denominator are properties of the bound computation."""
    if fact.metric == "failure_share" and fact.value != 50:
        return ("전체 로그 중 인증 실패 비중", "전체 기록에서 인증 실패의 비율"), (
            "절반을 넘" if fact.value > 50 else "절반보다 낮")
    if fact.metric in ("events_change", "failures_change", "alerts_change"):
        label = {"events_change": "로그 수", "failures_change": "인증 실패 건수",
                 "alerts_change": "경보 수"}[fact.metric]
        return (label,), "늘었" if fact.value > 0 else "줄었" if fact.value < 0 else "같"
    return None


def hypotheses(fact):
    if fact.value and fact.metric == "failures":
        return ("계정 주인이 로그인을 다시 시도", "사용자가 비밀번호를 잘못 입력")
    if fact.value and fact.metric == "tx":
        return ("백업 프로그램이 자료를 전송", "예약 작업이 데이터를 전송")
    return ()


def comparison_prefix(fact):
    if not fact.metric.endswith("_change"):
        return ""
    return "비교 구간보다 " if fact.value else "비교 구간과 "


def explain(fact, kind, phrase):
    """Accept a whole model-written sentence or none of it."""
    if not phrase or phrase != phrase.strip() or "\n" in phrase:
        return None
    source = fact.source
    if kind == "education" and fact.metric in DEFINITIONS:
        term, meanings = DEFINITIONS[fact.metric]
        if re.fullmatch(r"(?:쉽게 말해,? |여기서 |간단히 말해,? )?" + re.escape(term)
                        + r"(?:은|는|이란|란) " + alternatives(meanings)
                        + r"(?:입니다|이에요|예요|을 뜻합니다|를 뜻합니다|을 말해요|를 말해요)[.]?", phrase):
            return ["용어 설명", phrase]
    if kind in ("unknown", "limitation") and source in UNKNOWN:
        if re.fullmatch(r"(?:이 기록만으로는 |이 자료만으로는 |지금은 )?" + alternatives(UNKNOWN[source])
                        + r"(?:는)? (?:알 수 없|확인할 수 없|단정할 수 없|판단하기 어렵)(?:어요|습니다)[.]?", phrase):
            return ["확인 한계", phrase]
    if kind == "recommendation" and source in CHECKS:
        choice = alternatives(CHECKS[source])
        match = re.fullmatch(r"(?:먼저 |우선 |다음으로 )?(" + choice + r")(?:(?:과|와) (" + choice +
                             r"))?(?:을|를) (?:함께 |먼저 )?(?:확인|대조|비교)(?:하세요|해 보세요|해 주세요)[.]?", phrase)
        if match and match[1] != match[2]:
            return ["권장 확인", phrase]
    if kind == "possibility" and (causes := hypotheses(fact)):
        if re.fullmatch(r"(?:예를 들어,? |가령 )?" + alternatives(causes)
                        + r"했을 (?:수도 있습니다|수도 있어요|가능성이 있습니다)[.]?", phrase):
            return ["가능한 원인", phrase]
    if kind == "interpretation" and fact.kind == "calculation" and (rel := relation(fact)):
        labels, predicate = rel
        prefix = comparison_prefix(fact)
        if re.fullmatch(r"(?:즉,? |다시 말해,? |쉽게 말해,? )?" + alternatives(labels)
                        + r"(?:은|는|이|가) " + prefix + predicate + r"(?:습니다|어요)[.]?", phrase):
            return ["수치 해석", phrase]
    return None


def guide(offers):
    """Expose available concepts for this turn, with no source IDs or free text."""
    definitions, limits, checks, relations = {}, {}, {}, {}
    for f in offers:
        if definition := DEFINITIONS.get(f.metric):
            definitions[f.metric] = definition
        if f.source in UNKNOWN:
            limits[f.metric] = UNKNOWN[f.source]
        if f.source in CHECKS:
            checks[f.metric] = CHECKS[f.source]
        if rel := relation(f):
            labels, verb = rel
            prefix = comparison_prefix(f)
            relations[f.fact_id] = (labels, prefix + verb)
    return dict(definitions=definitions, relations=relations, limits=limits, checks=checks,
                hypotheses={f.metric: hypotheses(f) for f in offers if hypotheses(f)})
