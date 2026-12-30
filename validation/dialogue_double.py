"""Offline SDK double for automated tests and isolated UI acceptance only."""
import json

import httpx


# Scripted outputs for the five acceptance turns, not an application fallback.
QUESTIONS = (
    "설명해줘", "쉽게 설명해줘", "한 문장으로 요약해줘", "표로 정리해줘", "방금 답변을 더 쉽게 설명해줘",
)
PROSE = (
    "{{observed}} 이후 {{delay}}이 기록되어 {{threshold}}과 {{deadline}}을 충족했습니다.",
    "로그인이 여러 번 안 되다가 곧 성공했어요. 기록을 보면 {{observed}}였어요. 본인의 재시도일 수도 있어요.",
    "{{observed}} 뒤 {{delay}}이 관측됐지만 누가 로그인했는지는 알 수 없습니다.",
    "",
    "앞 표의 첫 줄은 {{observed}}예요. 그 뒤 로그인이 됐지만 본인이었는지 따로 확인해야 해요.",
)


def completion(payload):
    question = payload["question"]
    kind = "prose"
    rows = []
    if payload.get("scope") == "workspace":
        text = "{{compare_assessments}}" if "비교" in question else "{{list_assessments}}"
        limit = "저장 자료에 한정됩니다."
    elif "A" in payload["facts"]:
        text = "{{A}}" + (" 반면 {{B}}" if "B" in payload["facts"] else "")
        limit = "준비된 합성 자료에 한정됩니다."
    else:
        text = "{{observed}} 관측을 확인하고 추가 방어 로그와 대조하세요."
        limit = "접속자의 신원이나 의도를 단정할 수 없습니다."
        if question in QUESTIONS and "delay" in payload["facts"]:
            index = QUESTIONS.index(question)
            text = PROSE[index]
            if index == 2:
                kind = "sentence"
            if index == 3:
                kind = "table"
                rows = [{"label": "실패", "explanation": "{{observed}}"},
                        {"label": "이후", "explanation": "{{delay}}"}]
            if index == 4 and not payload["history"][-1]["answer"][0][0] == "실패":
                raise AssertionError("missing table in context")
    return dict(text=text, limitation=limit, rows=rows, format=kind, references=payload["references"])


def intercept(log):
    async def handle(_transport, request):
        assert str(request.url) == "https://api.openai.com/v1/responses"
        body = json.loads(request.content)
        assert body["store"] is False and body["tools"] == []
        assert body["text"]["format"]["strict"] is True
        payload = json.loads(body["input"][0]["content"])
        assert body["max_output_tokens"] == (192 if "available" in payload else 240 if "hints" in payload else 720)
        log.append(payload)
        if payload["question"] == "한도 오류":
            return httpx.Response(429, json={"error": {"message": "internal provider detail"}})
        data = completion(payload)
        fields = body["text"]["format"]["schema"]["properties"]
        if "review_after" in fields:
            data = dict(tools=data["tools"], review_after=data.get("review_after", True))
        if "basis" in fields:
            data = {**{k: v for k, v in data.items() if k in fields}, "basis": data.get("basis", list(payload["facts"]))}
        if "facts" in payload and payload["question"] == "인용 오류":
            data["references"] = ["invented"]
        if "facts" in payload and payload["question"] == "수치 오류":
            data["text"] = "{{observed}} 실패 999회"
        return httpx.Response(200, json={
            "id": "resp_test", "object": "response", "created_at": 1, "status": "completed",
            "model": body["model"], "tools": [], "parallel_tool_calls": False, "tool_choice": "none",
            "output": [{"type": "message", "id": "msg_test", "status": "completed",
                        "role": "assistant", "content": [{"type": "output_text", "annotations": [],
                                                         "text": json.dumps(data)}]}],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        })
    return handle
