import asyncio
from collections import Counter

from validation.v2_benchmark import evaluate
from validation.v2_questions import GROUPS


def test_offline_grading_against_calendar_and_case_fixtures(tmp_path):
    assert [len(g) for g in GROUPS.values()]==[15,20,15,15,10,10,10,5]
    result=asyncio.run(evaluate(tmp_path,"offline"))
    failures=[(r["id"],r["checks"]) for r in result["results"] if not r["passed"]]
    assert not failures
    assert result["requests"]==0
    assert Counter(r["status"] for r in result["results"])=={"done":85,"held":15}
    assert all(r["usage"] is None and r["cost"] is None for r in result["results"])


def test_grade_swapped_measurements():
    from validation.v2_benchmark import aligned_counts
    counts=dict(events=4,failures=3,previous_failures=1)
    assert not aligned_counts("인증 실패 · 현재 1건, 비교 3건",counts,False)
    assert not aligned_counts("관측 로그 3건 중 인증 실패 4건",counts,False)
    assert not aligned_counts("인증 실패 24건 중 최근 3건",counts,False)
    assert not aligned_counts("인증 실패 3건",counts,True)
    assert aligned_counts("로그 4건 중 인증 실패 3건",counts,False)
