from datetime import datetime
import pytest
from controller.network.periods import parse,Unclear
from controller.network.intelligence import choose
from controller.integrated import Selection

NOW=int(datetime(2026,12,30,12,0).timestamp())

def day(a):
    return datetime.fromtimestamp(a).date().isoformat()


@pytest.mark.parametrize("q,a,b",[
    ("오늘 인증 실패 기록 24건을 시간순으로 정리해줘.","2026-12-30","2026-12-30"),
    ("12월 17일 경보를 시간순으로 정리해줘.","2026-12-17","2026-12-18"),
    ("어제 7건을 검토해줘","2026-12-29","2026-12-30"),
    ("그제 24개","2026-12-28","2026-12-29"),
    ("지난주 이슈","2026-12-21","2026-12-28"),
    ("이번 주","2026-12-28","2026-12-30"),
    ("이번 달","2026-12-01","2026-12-30"),
    ("지난달","2026-11-01","2026-12-01"),
    ("2024년 2월 29일","2024-02-29","2024-03-01"),
    ("2026-10-28~2026-11-03","2026-10-28","2026-11-04"),
    ("12월 7일부터 12월 17일까지","2026-12-07","2026-12-18"),
    ("12월 7일부터 17일까지","2026-12-07","2026-12-18"),
    ("2025.12.27 ~ 2026.01.02","2025-12-27","2026-01-03"),
    ("전날","2026-12-29","2026-12-30"),
])
def test_calendar(q,a,b):
    span=parse(q,NOW)
    assert list(map(day,span.bounds[:2]))==[a,b]
    assert span.bounds[1]<=NOW+1
    window=choose(Selection(workspace=True),q,[],now=NOW)
    assert window.bounds(NOW)[:2]==span.bounds[:2]


@pytest.mark.parametrize("n,u",[(1,"시간"),(6,"시간"),(12,"시간"),(24,"시간"),(3,"일"),(7,"일"),(30,"일")])
def test_duration(n,u):
    a,b,c,d=parse(f"최근 {n}{u} 인증 24건",NOW).bounds
    assert b-a==d-c==n*(3600 if u=="시간" else 86400)
    assert d==a and b==NOW+1


@pytest.mark.parametrize("q",["12/17 경보","오늘 9시","오늘과 17일 경보 비교","금요일","30분 전","어제 11:00","2월 30일","2027-01-01","17일","3일","요즘","어제와 그제",
                         "2026-12-19 ~ 2026-12-10","지난달 오늘","12월 1일부터","최근 72시간","최근 700일"])
def test_unresolved(q):
    with pytest.raises(Unclear):
        parse(q,NOW)


def test_previous():
    assert parse("인증 24건과 IP 7개",NOW) is None
    a,b,c,d=parse("어제와 오늘을 비교",NOW).bounds
    assert [day(a),day(c)]==["2026-12-30","2026-12-29"] and b-a==d-c
    assert tuple(map(day,parse("지난달",NOW).bounds[2:]))==("2026-10-01","2026-11-01")
    assert tuple(map(day,parse("이번 주",NOW).bounds[2:]))==("2026-12-21","2026-12-23")
