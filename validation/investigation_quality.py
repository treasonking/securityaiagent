"""Opt-in seven-turn quality comparison on a temporary synthetic alert only."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

import httpx

from controller.dialogue_api import Dialogues, LogScope, Command
from controller.log_investigation import DesktopModel, Question, usage_meter
from controller.offline_logs import analyze, SAMPLES
from controller.repository import Repository
from validation.dialogue_double import intercept

PROMPTS = [
    "해당 경보를 설명해줘.", "중학생도 이해할 수 있도록 설명해줘.", "전문가 수준으로 분석해줘.",
    "핵심만 한 문장으로 정리해줘.", "방금 설명한 내용을 표로 바꿔줘.",
    "어떤 근거를 사용했어?", "현재 정보만으로 확정할 수 없는 것은 무엇이야?",
]
# Scripted acceptance responses. The production app never imports this module.
EXAMPLES = [
    "{{observed}} 뒤 {{delay}}이 확인되어 기준에 해당합니다.",
    "비밀번호를 여러 번 틀린 뒤 로그인한 상황이에요. 기록에는 {{observed}}가 남았어요.",
    "{{threshold}}과 {{deadline}}에 해당하는 {{observed}} 관측입니다. MFA와 세션 생성 이력을 대조하세요.",
    "{{observed}} 뒤 성공했지만 본인인지는 모릅니다.",
    "", "실패 횟수와 성공 시각을 사용했습니다. {{observed}} 및 {{delay}}입니다.",
    "{{observed}}만으로는 본인 재시도와 제삼자 접속을 구별할 수 없습니다.",
]


def scripted(payload):
    n = PROMPTS.index(payload["question"])
    return dict(format={3: "sentence", 4: "table"}.get(n, "prose"), text=EXAMPLES[n],
                rows=[dict(label="실패", explanation="{{observed}}"), dict(label="후속", explanation="{{delay}}")] if n == 4 else [],
                references=payload["references"], limitation="접속자의 신원과 의도는 확인할 수 없습니다.")


async def run(folder, live, maximum):
    model = os.environ["OPENAI_MODEL"] if live else DesktopModel("quality-double", lambda: "test-no-network")
    repo = Repository(folder / "test.db")
    sample = analyze(repo, "training", SAMPLES["exercise"], "exercise")
    service = Dialogues(repo, model, folder, 3600)
    service.session("test").method = "openai"
    scope = LogScope(analysis_id=sample["analysis_id"], section="alerts", number=2, page=1)
    dialog = await service.execute("training", "test", Command(scope=scope, action="read"))
    rows = []
    for question in PROMPTS[:maximum]:
        row = dict(question=question, requests=0, input_tokens=None, output_tokens=None)
        token = usage_meter.set(row)
        begin = time.perf_counter()
        try:
            command = Command(scope=scope, action="ask", revision=dialog["revision"],
                              prompt=Question(question=question, method="openai"))
            dialog = await service.execute("training", "test", command)
            answer = dialog["turns"][-1]["answer"]
            row.update(result=answer["narrative"], citations=len(answer["citations"]))
        except Exception as exc:
            row["error"] = getattr(exc, "status_code", "validation_failed")
        finally:
            usage_meter.reset(token)
            row["elapsed_ms"] = round((time.perf_counter()-begin)*1000, 1)
            if not live:
                row.update(input_tokens=None, output_tokens=None)
            rows.append(row)
        if "error" in row:
            break
    return dict(mode="live" if live else "sdk-double", live_calls=sum(r["requests"] for r in rows) if live else 0,
                rows=rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true")
    p.add_argument("--max-calls", type=int, choices=range(1, 8))
    args = p.parse_args()
    if args.live and (not args.max_calls or not all(os.environ.get(key) for key in ("OPENAI_MODEL", "OPENAI_API_KEY"))):
        p.error("Live verification requires an explicit call cap and server settings.")
    with tempfile.TemporaryDirectory() as directory:
        if args.live:
            data = asyncio.run(run(Path(directory), True, args.max_calls))
        else:
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", intercept([])), \
                    patch("validation.dialogue_double.completion", scripted):
                data = asyncio.run(run(Path(directory), False, 7))
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if any("error" in row for row in data["rows"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
