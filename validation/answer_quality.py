"""Korean sentence fixtures for the local SDK interceptor. No live client or scoring."""
from validation.v2_benchmark import double_response

QUESTIONS = (
    "이 로그를 설명해줘.",
    "컴퓨터를 잘 모르는 사람도 이해하게 설명해줘.",
    "전문가 수준으로 분석해줘.",
    "핵심만 세 줄로 요약해줘.",
    "왜 그렇게 판단했어?",
    "근거를 표로 보여줘.",
    "이전 시간대와 비교해줘.",
    "확실하게 알 수 없는 부분은 뭐야?",
    "방어 담당자가 먼저 확인할 사항을 알려줘.",
    "방금 설명에서 어려운 용어만 풀어줘.",
)


def korean_response(payload):
    """Use the offered concepts, never the expected metrics, test ID or turn number."""
    reply = double_response(payload)
    if "catalog" not in payload:
        return reply
    layout, intent, level = (payload[k] for k in ("layout", "intent", "level"))
    offers = payload["catalog"]
    language = payload.get("language", {})
    claims = []
    voice = {"beginner": "gentle", "expert": "technical"}.get(level, "direct")

    def emit(item, kind=None, phrase=""):
        claims.append(dict(fact_id=item["fact_id"], binding=item["binding"],
                           kind=kind or item["kind"], phrase=phrase, voice=voice))

    def define(item):
        term, choices = language["definitions"][item["binding"].split("/")[1]]
        marker = "은" if (ord(term[-1])-0xac00) % 28 else "는"
        emit(item, "education", f"여기서 {term}{marker} {choices[0]}입니다.")

    def interpret(item):
        pair = language.get("relations", {}).get(item["fact_id"])
        if pair:
            labels, verb = pair
            marker = "은" if (ord(labels[0][-1])-0xac00) % 28 else "는"
            emit(item, "interpretation", f"즉, {labels[0]}{marker} {verb}습니다.")

    first = offers[0]
    if payload.get("glossary"):
        for item in offers:
            emit(item)
            define(item)
    elif layout == "table" and intent == "evidence":
        for item in offers[:6]:
            emit(item)
    elif layout == "three" and first["binding"].startswith("current/events/"):
        voice = "compact"
        emit(first)
        for item in offers:
            if item["binding"].startswith("current/failures/"):
                emit(item)
                emit(item, "recommendation", "먼저 로그인 시각과 본인 활동 기록을 대조해 보세요.")
    elif layout != "prose":
        return reply
    elif payload["required_comparison"]:
        voice = "direct"
        emit(first)
        emit(next(i for i in offers if i["fact_id"] == payload["required_comparison"]))
        metric = first["binding"].split("/")[1]
        for item in offers:
            if item["binding"].startswith(f"change/{metric}_change/"):
                emit(item)
                interpret(item)
    elif intent == "priority" and "/high/" in first["binding"]:
        voice = "direct"
        emit(first)
        emit(first, "recommendation", "먼저 경보 시각과 원본 로그를 대조해 보세요.")
    elif "/events/" in first["binding"] and any("/failures/" in i["binding"] for i in offers):
        failed = next(i for i in offers if "/failures/" in i["binding"])
        if intent in ("limits", "causes"):
            voice = "direct"
        emit(first)
        if level == "beginner" and intent == "explain":
            define(first)
            emit(failed)
            emit(failed, "education", "인증 실패는 로그인 확인을 통과하지 못한 기록이에요.")
        else:
            emit(failed)
            if intent == "causes" or level == "expert" and intent == "explain":
                for item in offers:
                    if "/failure_share/" in item["binding"]:
                        emit(item)
                        interpret(item)
                        if intent != "causes":
                            emit(item, "education", "실패 비중은 인증 실패 건수를 전체 로그 수로 나눈 비율입니다.")
            if intent in ("limits", "causes"):
                emit(failed, "unknown", "이 기록만으로는 누가 로그인을 시도했는지 알 수 없습니다.")
            elif level != "expert":
                for item in offers:
                    if "/alerts/" in item["binding"]:
                        emit(item)
                        emit(item, "education", "경보는 다시 살펴볼 필요가 있다는 신호입니다.")
    else:
        return reply
    return dict(reply, claims=claims)
