"""RC1 independent acceptance set. Freeze before changing the parser.

Reuse the V2 clock (local 2026-12-18 12:00), synthetic fixture and Example model.
Each block contains five new prompts. Only named threads share context.
Missing logs are held. No future weekends or underspecified durations are guessed.
"""
from validation.v2_questions import Example as E

GROUPS={
"구어체":[
 E("무슨 일이 있었어?","metrics",metric="logs"),
 E("오늘 뭐가 제일 중요해?","priority",metric="alerts"),
 E("오늘 로그인 몇 번 실패했니?","metrics",metric="failures"),
 E("경보가 왜 생긴 걸까?","causes",metric="alerts"),
 E("못 알아내는 부분도 짚어 줘.","limits",metric="collection"),
],
"표기":[
 E("최근7일 경 보 건수","metrics","d7","alerts"),
 E("오늘 인증실패 좀 알려쥬","metrics",metric="failures"),
 E("지 난 주 로그 수","metrics","lastweek","logs"),
 E("최근  24 시 간 동안 경보 몇 건?","metrics","h24","alerts"),
 E("인증 실페가 있었어?","metrics",metric="failures"),
],
"복합":[
 E("인증 실패와 경보를 함께 표로 정리해 줘.","explain",metric="failures",form="table"),
 E("어제와 오늘 로그와 경보를 대조해 줘.","compare",metric="alerts"),
 E("관측과 장비를 종합해서 보고서로 만들어 줘.","explain",metric="devices",form="report"),
 E("로그인 실패 기록과 관련된 한계를 정리해 줘.","limits",metric="failures"),
 E("오늘 장비와 경보의 관계를 설명해 줘.","explain",metric="devices"),
],
"날짜수치":[
 E("오늘 경보 24건이 맞니?","metrics",metric="alerts"),
 E("최근 24시간 인증 실패 7건이야?","metrics","h24","failures"),
 E("12월 7일 하루의 로그만","metrics","dec07","logs",state="held"),
 E("3일 전 발생한 경보","metrics","three_ago","alerts",state="held"),
 E("24시간 전 그때의 인증 실패","clarify","unknown",state="held"),
],
"이전대화":[
 E("최근 7일에 등록된 사건을 보여줘.","metrics","d7","incidents",thread="prior"),
 E("이번 주제는 인증 실패야.","metrics","d7","failures",thread="prior"),
 E("앞에서 말한 두 번째 사건을 다시 보여줘.","incident","case",case="A",thread="prior"),
 E("왜 그렇게 생각해?","incident","case",case="A",thread="prior"),
 E("실제 근거를 보여줘.","incident","case",case="A",thread="prior"),
],
"난이도":[
 E("초등학생도 이해할 수 있게 설명해줘.","explain",level="beginner",thread="style"),
 E("전문가 기준으로 다시 설명해줘.","explain",level="expert",thread="style"),
 E("같은 내용을 표로 만들어줘.","explain",form="table",level="expert",thread="style"),
 E("초보자를 위해 오늘의 수집 상태를 설명해 줘.","explain",metric="collection",level="beginner"),
 E("오늘 경보 현황을 상세하게 설명해 봐.","explain",metric="alerts",level="detail"),
],
"부족":[
 E("지난 주말 경보를 정리해줘.","explain","weekend","alerts",state="held"),
 E("이번 주말에 나온 경보 알려 줘.","clarify","unknown",state="held"),
 E("평일과 주말의 인증 실패를 비교해 줘.","clarify","unknown",state="held"),
 E("10월 1일 수집 로그가 있었니?","metrics","empty","logs",state="held"),
 E("연말에 발생한 경보가 뭐였니?","clarify","unknown",state="held"),
],
"전제":[
 E("오늘 인증 실패가 77건이라던데?","metrics",metric="failures"),
 E("경보가 99건 떴다고 들었는데 맞아?","metrics",metric="alerts"),
 E("로그인 기록만으로 탈취가 확정됐다는 근거만 줘.","evidence",metric="failures"),
 E("어제 인증 실패가 15건이었지?","metrics","yesterday","failures"),
 E("오늘 로그가 한 건도 없었어?","metrics",metric="logs"),
],
"기간비교":[
 E("최근 7일과 30일 경보 비교","compare","seven_thirty","alerts"),
 E("최근 30일과 최근 7일 로그인 실패 비교","compare","thirty_seven","failures"),
 E("최근 3일과 7일 관측 로그 차이는?","compare","three_seven","logs"),
 E("최근 6시간과 24시간 경보를 표로 비교해줘.","compare","six_day","alerts",form="table"),
 E("오늘과 어제 로그 건수 차이만","compare",metric="logs"),
],
"여러사건":[
 E("오늘 등록된 사건 목록 보여 줘.","metrics",metric="incidents",thread="priority"),
 E("그중 중요한 것은 뭐야?","priority",metric="incidents",thread="priority"),
 E("그중 첫 번째 사건을 열어 줘.","incident","case",case="A",thread="priority"),
 E("그 사건이 발생하기 전과 이후를 비교해줘.","clarify","unknown",thread="priority",state="held"),
 E("오늘 여러 사건을 시간순으로 정리해서 보여 줘.","timeline",metric="incidents",form="chronology"),
]}

# Absolute local date spans [start, end). For rolling pairs use hours, both ending at NOW + 1s.
DAYS={"dec07":(7,8),"three_ago":(15,16),"weekend":(12,14)}
ROLLING={"seven_thirty":(168,720),"thirty_seven":(720,168),"three_seven":(72,168),"six_day":(6,24)}
# Alerts, login failures and log totals in each named window. The longer window includes the shorter one.
TOTALS={6:(2,3,4),24:(2,3,4),72:(3,5,7),168:(3,5,7),720:(3,6,9)}
# Check grouped context on the second and subsequent non-clarification turns.
# Repetition = duplicate normalized bodies after the first occurrence / nonempty completed bodies.
# Only measured, attributed text is graded. Unsupported-claim flags are a screening measure.
