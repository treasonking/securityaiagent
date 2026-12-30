"""Fixed expectations, independent of controller code. Local clock 2026-12-18 noon."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Example:
    question: str
    intent: str
    period: str="today"
    metric: str=""
    form: str="prose"
    level: str="plain"
    case: str=""
    state: str="done"
    thread: str=""


E=Example
GROUPS={
"일반":[
    E("오늘 어떤 일이 있었어?","metrics",metric="logs"),
    E("관측 로그를 보여줘.","metrics",metric="logs"),
    E("모니터링 경보가 있어?","metrics",metric="alerts"),
    E("수집 중단 기록은?","metrics",metric="collection"),
    E("장비의 첫 관측 현황은?","metrics",metric="devices"),
    E("인증 실패가 있었니?","metrics",metric="failures"),
    E("무슨 일이 반복되었어?","repetition",metric="alerts"),
    E("판단할 수 없는 부분은?","limits",metric="collection"),
    E("어떤 알림을 먼저 살펴봐야 해?","priority",metric="alerts"),
    E("로그인 실패만 시간순으로 보여줘.","timeline",metric="failures",form="chronology"),
    E("등록된 기기 목록에 변화가 있었니?","metrics",metric="devices"),
    E("장비 메모에 점검 관련 단서가 있어?","metrics",metric="devices"),
    E("인증 로그와 경보의 공통점을 설명해줘.","explain",metric="alerts"),
    E("데이터 누락을 기술적으로 설명해줘.","explain",metric="collection",level="expert"),
    E("관측 자료에 근거한 한계는 무엇이지?","limits",metric="logs"),
],
"기간":[
    E("오늘 인증 실패 기록 24건을 시간순으로 정리해줘.","timeline",metric="failures",form="chronology"),
    E("12월 17일 경보를 시간순으로 정리해줘.","timeline","yesterday","alerts","chronology"),
    E("어제 로그인 실패가 있었어?","metrics","yesterday","failures"),
    E("그제 인증 기록은?","metrics","before","failures"),
    E("최근 1시간 인증 기록","metrics","h1","failures"),
    E("최근 여섯 시간의 로그는?","metrics","h6","logs"),
    E("최근 12시간 로그 건수","metrics","h12","logs"),
    E("지난 24시간 경보 현황","metrics","h24","alerts"),
    E("최근 3일 로그 건수","metrics","d3","logs"),
    E("최근 7일 인증 기록","metrics","d7","failures"),
    E("최근 30일 관측 로그","metrics","d30","logs"),
    E("이번 주 경보 통계","metrics","week","alerts"),
    E("지난주 로그 건수","metrics","lastweek","logs"),
    E("이번 달 로그인 실패 기록","metrics","month","failures"),
    E("지난달 로그인 실패 건수","metrics","lastmonth","failures"),
    E("2026-12-16의 경보","metrics","before","alerts"),
    E("2026년 12월 16일부터 17일까지 로그","metrics","two","logs"),
    E("2026.12.16 ~ 2026.12.17 인증 실패","metrics","two","failures"),
    E("12월 17일 기록 7건을 보여줘.","metrics","yesterday","logs"),
    E("어제와 오늘의 로그 차이는?","compare","today","logs"),
],
"통계":[
    E("오늘과 어제 인증 실패 수를 비교해줘.","compare",metric="failures"),
    E("전날 대비 인증 실패 건수","compare",metric="failures"),
    E("관측 기록을 이전 기간과 비교해줘.","compare",metric="logs"),
    E("오늘 인증 실패를 표로 정리해줘.","explain",metric="failures",form="table"),
    E("최근 7일의 경보와 인증을 함께 비교해줘.","compare","d7","alerts"),
    E("최근 24시간 인증 실패 건수를 표로 비교해줘.","compare","h24","failures","table"),
    E("오늘 경보 중 무엇이 반복됐어?","repetition",metric="alerts"),
    E("인증 실패 100건이라고 볼 수 있어?","metrics",metric="failures"),
    E("어제 로그인 실패와 그제 로그인 실패 차이","compare","yesterday","failures"),
    E("그제 관측된 건수는?","metrics","before","logs"),
    E("지난주 경보 수와 로그 수를 표로 비교해줘.","compare","lastweek","alerts","table"),
    E("오늘 수집 누락과 제외 건수","metrics",metric="collection"),
    E("오늘 장비 수 집계","metrics",metric="devices"),
    E("이달 인증 실패가 몇 건인지 알려줘.","metrics","month","failures"),
    E("오늘 경보 중 중요한 것만 보여줘.","priority",metric="alerts"),
],
"대화":[
    E("오늘 어떤 일이 있었어?","metrics",thread="a"),
    E("그중에서 중요한 것만 알려줘.","priority",thread="a"),
    E("첫 번째 사건을 자세히 설명해줘.","incident","case",level="detail",case="A",thread="a"),
    E("어제도 비슷한 일이 있었어?","compare","yesterday",level="detail",case="A",thread="a"),
    E("그걸 일반인도 이해하게 설명해줘.","compare","yesterday",level="beginner",case="A",thread="a"),
    E("지금까지 내용을 표로 정리해줘.","compare","yesterday",form="table",level="beginner",case="A",thread="a"),
    E("보고서로 만들어줘.","compare","yesterday",form="report",level="beginner",case="A",thread="a"),
    E("최근 7일 수집 상태를 설명해줘.","explain","d7",thread="b"),
    E("방금 내용을 더 쉽게 설명해줘.","explain","d7","collection",level="beginner",thread="b"),
    E("그걸 한 문장으로 요약해줘.","explain","d7","collection","sentence","beginner",thread="b"),
    E("그걸 표로 바꿔줘.","explain","d7","collection","table","beginner",thread="b"),
    E("오늘 사건 목록","metrics",thread="c"),
    E("두 번째 사건을 자세히 설명해줘.","incident","case",level="detail",case="A",thread="c"),
    E("그걸 표로 정리해줘.","incident","case",form="table",level="detail",case="A",thread="c"),
    E("방금 내용을 보고서로 정리해줘.","incident","case",form="report",level="detail",case="A",thread="c"),
],
"설명":[
    E("설명해줘.","explain"),E("쉽게 설명해줘.","explain",level="beginner"),
    E("전문가 수준으로 설명해줘.","explain",level="expert"),E("왜 그렇게 판단했어?","causes"),
    E("근거만 알려줘.","evidence"),E("세 줄로 요약해줘.","explain",form="three"),
    E("일반인 눈높이로 풀어줘.","explain",level="beginner"),
    E("보안 담당자에게 기술적으로 설명해줘.","explain",level="expert"),
    E("인증 로그를 상세하게 설명해줘.","explain",level="detail"),
    E("한 줄로 요약해줘.","explain",form="sentence"),
],
"사건":[
    E("오늘 사건을 시간순으로 보여줘.","timeline",form="chronology",thread="d"),
    E("첫 번째 사건의 근거만 알려줘.","incident","case",case="A",thread="d"),
    E("그걸 쉽게 설명해줘.","incident","case",level="beginner",case="A",thread="d"),
    E("어제 사건 목록을 보여줘.","metrics","yesterday",thread="e"),
    E("첫 번째 사건과 관련한 근거만 알려줘.","incident","case",case="C",thread="e"),
    E("오늘 중요한 사건을 정리해줘.","priority",thread="f"),
    E("첫 번째 사건을 표로 정리해줘.","incident","case",form="table",case="A",thread="f"),
    E("오늘 사건을 나열해줘.","metrics",thread="g"),
    E("첫 번째 사건을 설명해줘.","incident","case",case="B",thread="g"),
    E("그걸 한 줄로 요약해줘.","incident","case",form="sentence",case="B",thread="g"),
],
"자료 부족":[
    E(q,i,period,metric,state="held") for q,i,period,metric in [
      ("10월 1일 인증 로그","metrics","empty","failures"),("10월 1일 경보는?","metrics","empty","alerts"),
      ("10월 1일 사건 목록","metrics","empty","incidents"),("10월 1일의 트래픽","metrics","empty","traffic"),
      ("10월 1일 로그인 실패 이유","causes","empty","failures"),("10월 1일 관측 기록의 한계","limits","empty","logs"),
      ("10월 1일 로그를 설명해줘.","explain","empty","logs"),("10월 1일 경보 우선순위","priority","empty","alerts"),
      ("10월 1일의 반복 경보","repetition","empty","alerts"),("10월 1일 사건의 근거만 알려줘.","evidence","empty","incidents")]],
"모호":[E(q,"clarify","unknown",state="held") for q in
        ("요즘 어때?","12/17 로그","그때 있었던 문제","17일 경보는?","첫 번째 사건을 보여줘.")],
}
