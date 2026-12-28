"""Ten synthetic turns. Static SDK replies verify plumbing, never live model quality."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

import httpx

from controller import assessment_reader
from controller.agent_tools import Sources
from controller.dialogue_api import Dialogues
from controller.integrated import Selection
from controller.log_investigation import DesktopModel, Question
from controller.offline_logs import ROOT, analyze
from controller.orchestrator import Job, Scope
from controller.repository import Repository
from validation.dialogue_double import intercept

PROMPTS = [
    "해당 결과를 설명해줘.", "초등학생도 이해할 수 있게 설명해줘.", "보안 전문가 수준으로 분석해줘.",
    "한 문장으로 요약해줘.", "표로 정리해줘.", "방금 설명한 내용의 근거를 알려줘.",
    "판단할 수 없는 부분은 무엇이야?", "수정 전후의 차이를 설명해줘.",
    "추가로 필요한 증거를 알려줘.", "전체 분석 내용을 한국어로 요약해줘.",
]
EXAMPLES = [
    "선택한 기록의 판정입니다. {{get_assessment_detail}}",
    "허락을 확인하는 문지기처럼 다른 사람의 자료를 볼 수 있는지 살폈어요. {{get_assessment_detail}}",
    "접근 정책의 교차 조회 대조군을 비교했습니다. {{get_assessment_detail}}",
    "선택 범위의 결과는 {{get_assessment_detail}}입니다.",
    "", "앞 표의 근거는 {{get_assessment_evidence}}입니다.",
    "실제 피해는 확인할 수 없습니다. {{get_assessment_detail}}",
    "{{compare_assessments}} 근거는 {{get_assessment_evidence}}입니다.",
    "다른 정책 경로의 승인 기록이 더 필요합니다. {{get_assessment_evidence}}",
    "{{get_assessment_detail}} 연관 관측은 {{correlate_saved_observations}}입니다.",
]


def scripted(payload):
    n = PROMPTS.index(payload["question"])
    if "available" in payload:
        reads = payload["results"]
        if not reads:
            tools = (["compare_assessments"] if n == 7 else ["get_assessment_evidence"]
                     if n in (5, 8) else ["get_assessment_detail"])
        elif "compare_assessments" in reads and "RESOLVED" in reads["compare_assessments"] and len(reads) == 1:
            tools = ["get_assessment_evidence"]
        elif n == 9 and len(reads) == 1:
            tools = ["correlate_saved_observations"]
        elif n == 4 and len(reads) == 1:
            tools = ["get_assessment_evidence"]
        else:
            tools = []
        return dict(tools=tools, done=not tools)
    return dict(format={3: "sentence", 4: "table"}.get(n, "prose"), text=EXAMPLES[n],
                rows=[dict(label="판정", explanation="{{get_assessment_detail}}"),
                      dict(label="근거", explanation="{{get_assessment_evidence}}")] if n == 4 else [],
                references=payload["references"], limitation="선택한 관측 범위에 한정합니다.")


async def run(folder, live, cap):
    model = os.environ["OPENAI_MODEL"] if live else DesktopModel("sdk-double", lambda: "test-no-network")
    repo = Repository(folder / "history.sqlite3")
    service = Dialogues(repo, model, folder, 3600)
    runs = assessment_reader.catalogue(folder)
    keys = [next(i["run"] for i in runs if name in i["label"])
            for name in ("cookie-vulnerable-function-normal", "cookie-fixed-function-normal")]
    sample = analyze(repo, "training", ROOT / "samples/linked.jsonl", "linked")
    scope = Scope(selection=Selection(workspace=True, runs=keys, analysis=sample["analysis_id"]))
    history, rows = [], []
    attempts = 0
    for question in PROMPTS:
        if attempts + 4 > cap:
            break
        job = Job(scope, Question(question=question, method="openai"))
        start = time.perf_counter()
        await job.run(Sources(service, "training", scope.selection, None), model, history)
        elapsed = round((time.perf_counter() - start) * 1000, 1)
        attempts += job.usage["requests"]
        rows.append(dict(question=question, status=job.status, error=job.error, ms=elapsed,
                         tokens=job.usage if live else None, tools=job.plans, result=job.answer))
        if job.status != "done":
            break
        history.append(job)
    return dict(mode="live" if live else "sdk-double", live_calls=attempts if live else 0, rows=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--max-calls", type=int, choices=range(4, 41))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        if args.live:
            if not args.max_calls or not all(os.getenv(k) for k in ("OPENAI_API_KEY", "OPENAI_MODEL")):
                parser.error("Set a model, key and explicit cap.")
            result = asyncio.run(run(Path(directory), True, args.max_calls))
        else:
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", intercept([])), \
                    patch("validation.dialogue_double.completion", scripted):
                result = asyncio.run(run(Path(directory), False, 40))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if len(result["rows"]) != 10 or result["rows"][-1]["status"] != "done":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
