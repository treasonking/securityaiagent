"""Local calendar boundaries for saved observations. All ends are exclusive."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import re
import unicodedata

from controller.network.brief import Window, stamp


class Unclear(ValueError):
    """Only application-authored explanations reach the client."""


@dataclass(frozen=True)
class Interval:
    name: str
    bounds: tuple[int, int, int, int]

    def public(self):
        a,b,c,d=self.bounds
        return {"time_range":[stamp(a),stamp(b)], "comparison_range":[stamp(c),stamp(d)]}


def local(day):
    return int(datetime.combine(day,time.min).timestamp())


def screen(w, now):
    return Interval(w.period,w.bounds(now))


def calendar(name, start, end, now, previous=None):
    # Calendar arithmetic before conversion also handles days with 23/25 hours.
    if not 0 < (end-start).days <= 90 or start.year<1971 or end.year>2099:
        raise Unclear("시작과 종료 순서와 90일 이내인지 확인하세요.")
    if end>datetime.fromtimestamp(now).date()+timedelta(days=1):
        raise Unclear("미래 날짜는 조회할 수 없습니다. 관측한 날짜를 지정하세요.")
    a,b=local(start),min(local(end),now+1)
    before=previous or start-(end-start)
    if b==local(end):
        limit=a
    else:
        elapsed=datetime.fromtimestamp(b)-datetime.combine(start,time.min)
        limit=min(a,int((datetime.combine(before,time.min)+elapsed).timestamp()))
    return Interval(name,(a,b,local(before),limit))


KDATE=r"(?<![0-9])(?:(?P<year>[0-9]{4})\s*년\s*)?(?P<month>[0-9]{1,2})\s*월\s*(?P<day>[0-9]{1,2})\s*일"
ISO=r"(?<![0-9])(?P<y>[0-9]{4})\s*[-./]\s*(?P<m>[0-9]{1,2})\s*[-./]\s*(?P<d>[0-9]{1,2})(?![0-9])"
ATOM=re.compile(ISO+"|"+KDATE+r"|(?P<word>그저께|그제|어제|오늘|금일|전일)")
SPAN=re.compile(r"(?<!\d)(?:(?P<prefix>최근|지난|직전|과거)\s*)?(?P<count>\d+|한|일곱|세|여섯|열두|이십사)\s*(?P<unit>시간|일)(?![정자시])")
CAL=re.compile(r"(?:지난|이번|이\s*번|저번)\s*(?:주|달)|금월|전월")
COMPARE=re.compile(r"비교|대비|차이|얼마나|달라|어제와\s*오늘|전날|이전\s*(?:기간|구간)|전일|증감")
CONNECT=re.compile(r"\s*(?:부터|에서|~|〜|–|—|-)\s*")
WORDS={"한":1,"세":3,"일곱":7,"여섯":6,"열두":12,"이십사":24}


def _date(m, today, year=None):
    if m["word"]:
        return today-timedelta(days={"그제":2,"그저께":2,"어제":1,"전일":1}.get(m["word"],0))
    try:
        return date(int(m["year"] or m["y"] or year or today.year),
                    int(m["month"] or m["m"]),int(m["day"] or m["d"]))
    except (ValueError, OverflowError):
        raise Unclear("달력에 있는 연·월·일을 지정하세요.") from None


def _parse(text, now):
    today=datetime.fromtimestamp(now).date()
    days=list(ATOM.finditer(text))
    # Do not re-interpret the day of a date as a duration.
    rest=ATOM.sub(" ",text)
    rest=re.sub(r"(?:부터|~|에서)\s*\d{1,2}\s*일(?:까지)?","",rest) if days else rest
    months=list(CAL.finditer(rest))
    durations=[m for m in SPAN.finditer(rest) if m["prefix"] or m["unit"]=="시간"
               or re.match(r"간| 동안",rest[m.end():])]
    if "전날" in rest and not days and not (months or durations) and "비교" not in rest and "대비" not in rest:
        return calendar("전날",today-timedelta(days=1),today,now)
    if re.search(r"\d+\s*/\s*\d+|\d+\s*(?:년|월)|며칠|요즘|언젠가|얼마\s*전|지난번|그때|다음\s*(?:달|주)|내일|모레|지난\s*날",rest):
        raise Unclear("연·월·일 또는 최근 며칠인지 지정하세요.")
    if len(months)==2 and COMPARE.search(rest) and not (days or durations):
        kind={x[0].replace(" ","") for x in months}
        if kind=={"이번주","지난주"} or kind=={"이번달","지난달"}:
            months=[m for m in months if m[0].startswith("이번")]
    if sum(map(bool,[days,months,durations]))>1 or len(durations)>1 or len(months)>1:
        raise Unclear("기간 표현이 겹칩니다. 조회할 기간 하나를 선택하세요.")
    if re.search(r"오전|오후|\d+\s*시(?!간)|\d+:\d+|\d+\s*분\s*(?:전|동안|간)|(?:지난|이번|다음)?\s*[월화수목금토일]요일",rest):
        raise Unclear("시각이나 요일만으로 구간을 정할 수 없습니다. 날짜 또는 지원하는 시간 창을 선택하세요.")
    if days:
        if re.search(r"(?<!\d)\d+\s*일(?![정자시])",rest):
            raise Unclear("비교할 날짜의 월과 일을 모두 지정하세요.")
        values=[_date(m,today) for m in days]
        tail=rest.strip()
        short=re.search(r"^\s*(?:부터|~|에서)\s*(\d{1,2})\s*일(?:까지)?",text[days[0].end():])
        if len(days)==1 and short:
            try:
                values.append(values[0].replace(day=int(short[1])))
            except ValueError:
                raise Unclear("종료일이 올바르지 않습니다.") from None
        if len(values)==1:
            if re.search(r"부터|~|까지",tail):
                raise Unclear("시작일과 종료일을 모두 적어 주세요.")
            if days[0]["word"] in ("오늘","금일"):
                return screen(Window(),now)
            return calendar("날짜",values[0],values[0]+timedelta(days=1),now)
        if len(values)!=2:
            raise Unclear("두 날짜를 범위 또는 비교로 지정하세요.")
        if len(days)==2:
            between=text[days[0].end():days[1].start()]
            if not CONNECT.fullmatch(between):
                if not COMPARE.search(text):
                    raise Unclear("두 날짜를 비교할지, 두 날짜 사이를 조회할지 알려주세요.")
                first,last=sorted(values)
                current=calendar("비교",last,last+timedelta(days=1),now)
                if first==last or first.year<1971:
                    raise Unclear("서로 다른 두 날짜를 지정하세요.")
                a,b=current.bounds[:2]
                finish=local(first+timedelta(days=1))
                if last==today:
                    finish=int((datetime.fromtimestamp(b)-(last-first)).timestamp())
                return Interval("today" if last==today and (last-first).days==1 else "날짜 비교",
                                (a,b,local(first),finish))
            values[1]=_date(days[1],today,values[0].year)
        return calendar("지정 기간",values[0],values[1]+timedelta(days=1),now)
    if durations:
        m=durations[0]
        n=WORDS.get(m["count"])
        if n is None:
            n=int(m["count"]) if m["count"].isdigit() else 0
        hours=m["unit"]=="시간"
        if n not in ((1,6,12,24) if hours else (1,3,7,30)):
            raise Unclear("최근 1·6·12·24시간 또는 1·3·7·30일 중 선택하세요.")
        span=n*(3600 if hours else 86400)
        name="week" if span==604800 else "24h" if span==86400 else "최근 "+str(n)+m["unit"]
        return Interval(name,(now+1-span,now+1,now+1-2*span,now+1-span))
    if months:
        word=months[0][0]
        prior=bool(re.search(r"지난|저번|전월",word))
        if word.endswith("주"):
            a=today-timedelta(days=today.weekday()+7*prior)
            return calendar(word,a,today+timedelta(days=1) if not prior else a+timedelta(days=7),now,
                            a-timedelta(days=7))
        a=today.replace(day=1)
        end=a if prior else today+timedelta(days=1)
        if prior:
            a=(a-timedelta(days=1)).replace(day=1)
        return calendar(word,a,end,now,(a-timedelta(days=1)).replace(day=1))
    if re.search(r"(?<!\d)\d+\s*일(?![정자시])|전날|최근\s*한\s*달|지난\s*기간|오전|오후|\d+시",rest):
        if "전날" in rest and ("대비" in rest or "비교" in rest):
            return None
        raise Unclear("기간이 모호합니다. 연·월·일 또는 지원하는 기간을 알려주세요.")
    return None


def parse(question, now):
    text=unicodedata.normalize("NFKC",question)
    text=re.sub(r"(?:최근|지난)?\s*일주일","최근 7일",text)
    text=re.sub(r"최근\s*하루","최근 1일",text)
    text=text.replace("이달","이번 달").replace("어제랑 오늘","어제와 오늘")
    text=re.sub("오늘과 어제","어제와 오늘",text)
    text=re.sub(r"(?:어제|전일)\s*(?:보다|대비)\s*오늘","어제와 오늘",text)
    text=re.sub(r"전일\s*(?:대비|비교)","전날 비교",text)
    try:
        return _parse(text,now)
    except (OverflowError,OSError,ValueError) as exc:
        if isinstance(exc,Unclear):
            raise
        raise Unclear("유효한 날짜와 기간을 입력하세요.") from None
