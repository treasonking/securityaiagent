"""An explicitly bounded projection for the existing Job and grounded writer."""
import asyncio
import re
import time

from fastapi import HTTPException
from controller.network import alerts, brief, cases

KEY = "period_observation"
AUTO = re.compile(r"오늘.*(?:일이|변화|무슨|요약해 줘)|어제.*오늘|24\s*시간|7\s*일|일주일|처음.*장비|트래픽.*(?:이유|원인)|"
                  r"시간순|우선순위|현재 자료로|장비 메모|수집.*누락|인증 실패.*기록")
FORMATS = (
    ("table",r"표로|표 형태|표 형식|비교표"),("sentence",r"한\s*(줄|문장)|짧게"),
    ("chronology",r"시간순|타임라인"),("report",r"보고서"),("expert",r"전문가|기술적|전문적"),
    ("beginner",r"쉽게|초보|어린이|초등|쉽게|쉬운|일반인"),("detail",r"자세|상세|구체"),
)


def choose(scope,question,history):
    if scope.period:
        return scope.period
    if scope.monitoring:
        return None
    last=history[-1].context.get("period") if history and history[-1].context else None
    if not AUTO.search(question):
        if last and re.search(r"방금|그럼|그걸|그중|앞서|위 내용|그 이유|다시|더 쉽게|표로|한 줄|더 자세",question):
            return last
        return None
    period="week" if re.search("7\\s*일|일주일",question) else "24h" if "24" in question else "today"
    return brief.Window(period=period)


def facts(d):
    if "case" in d:
        row=d["case"]
        proof=row["proof"]
        title,advice=alerts.TYPES[row["kind"]]
        events=sorted(e["at"] for e in proof["events"] if "at" in e)
        timeline=" → ".join(brief.stamp(t) for t in events[:6])
        return {"사건":f"{title} · {cases.STATES[row['status']]} · 중요도 {cases.LEVELS[row['severity']]} · "
                f"경보 근거 {proof['count']}건 · 연결 사건 {len(row['linked'])}건",
                "시간순":timeline or "시간이 있는 근거 없음",
                "검토":f"변경 이력 {len(row['history'])}건 · 메모 {'있음' if row['note'] else '없음'}"}
    types=" / ".join(f"{x['title']} {x['count']}건" for x in d["kinds"])
    ordered=sorted([(r["last_at"],r["title"]) for r in d["timeline"]]+[(r["at"],r["label"]) for r in d["logs"]])
    events=" → ".join(f"{brief.stamp(at)[5:19]} {title}" for at,title in ordered[-6:])
    n,managed,noted,fresh=d["inventory"]
    tags=", ".join(f"{k} 언급 {v}대" for k,v in d["tags"].items())
    saved=d["saved"]
    group_notes=", ".join(f"{key} 조회 {count}건" for key,count in d["categories"].items())
    return {"관측":brief.summary(d),"송수신":brief.traffic(d),
            "장비":f"등록 {n}대, 관리 {managed}대, 첫 관측 {fresh}대 · 메모 있는 장비 {noted}대 " + tags,
            "경보":(types or "경보 기록 없음")+f" · 기간과 무관한 현재 검토 대상 사건 {len(d['pending'])}건",
            "시간순":events or "시각이 있는 기록 없음",
            "수집":f"등록한 출처 {d['sources'][0]}개, 현재 수집 설정 {d['sources'][1]}개, 오류 {d['sources'][2]}개 · "+brief.missing(d),
            "별도 이력":f"로그 분석 전체 {d['uploaded'][0]}건 · 경보 {d['uploaded'][1]}건 · 최근 저장 분석 {len(saved)}건 중 "
                        f"완료 {sum(r['status']=='done' for r in saved)}건. {group_notes} 기간 내 이벤트와 별개입니다."}


def explain_local(d,question,style,previous):
    data=facts(d)
    limits=("등록 당시의 경보 사본으로 실제 영향과 인과관계를 확인할 수 없습니다." if "case" in d else brief.missing(d))
    pick=next((k for k,pattern in (("송수신","트래픽|송수신|송신량"),("장비","장비|메모"),("수집","누락|수집|판단할 수 없"),
                 ("경보","반복|우선순위|사건|경보"),("시간순","시간순|타임라인"),("별도 이력","저장|분석 이력"))
               if k in data and re.search(pattern,question)),None)
    if pick is None and "사건" in data and "메모" in question:
        pick="검토"
    if pick is None and re.search("방금|그럼|그걸|앞서|더 쉽게|위 내용|다시|그 이유",question):
        pick=previous
    pick=pick if pick in data else next(iter(data))
    advice=brief.advice(d)
    why="관측만으로 원인을 특정할 수 없습니다."
    if pick=="사건":
        if "로그인" in data[pick]:
            why="사용자 본인의 재시도일 수도 있습니다. 접속자와 실제 영향을 확인하지 못했습니다."
    elif pick=="송수신":
        if (d.get("delta") or 0)>0:
            why="백업이나 업데이트가 가능한 설명입니다. 작업 기록을 대조해야 합니다."
        else:
            why="이 구간의 증가를 확인할 근거가 부족합니다. 실행 중인 작업은 알 수 없습니다."
    elif pick=="장비":
        why="기록을 처음 받았거나 장비가 바뀌었을 수 있습니다. 메모의 언급은 확인 단서입니다."
    elif "인증" in question or "로그인" in str(data.get("사건","")):
        why="사용자의 재시도나 잘못된 설정도 가능합니다. 접속자의 신원은 확인되지 않았습니다."
    if pick=="장비":
        advice="장비 등록 기록과 담당자의 작업 일정을 먼저 확인하세요."
    if pick=="수집":
        advice="출처별 마지막 수신 시각과 파일 제외 기록을 확인하세요."
    if pick=="송수신":
        advice="주 연결의 관측 분 수와 같은 시간대의 백업·업데이트 일정을 대조하세요."
    if "우선" in question and d.get("pending"):
        first=d["pending"][0]
        advice="미종결 사건 중 "+cases.LEVELS[first["severity"]]+" 중요도의 "+alerts.TYPES[first["kind"]][0]+"부터 확인하세요. "+alerts.TYPES[first["kind"]][1]
    if "반복" in question and "kinds" in d:
        repeated=[f"{k['title']} {k['count']}건" for k in d["kinds"] if k["count"]>1]
        data["경보"]=("같은 종류의 경보가 여러 건 있습니다. "+", ".join(repeated) if repeated
                    else "해당 기간에 같은 종류의 경보가 여러 건 기록되지는 않았습니다.")+" 합쳐진 경보 안의 반복은 별도입니다."
    if style=="expert" and "case" not in d:
        data["계산 기준"]="시작 이상·종료 미만, 경보는 마지막 관측 시각 기준. 송신 변화는 기록된 분당 평균의 차이입니다."
    if "case" in d and style=="expert":
        data["집계 기준"]="등록 시점 사본 기준입니다. 원래 경보에서 이후 변화를 별도로 확인하세요."
    text=data[pick]
    rows=[]
    if style=="sentence":
        if pick=="송수신" and d["delta"] is not None:
            text=f"기록된 분당 송신 변화는 {d['delta']:+,}바이트"
        else:
            text=re.split(" · |[.] ",text)[0].rstrip(".")
        text+=" — 원인은 미확인입니다."
    elif style=="table":
        rows=[[k,v] for k,v in data.items()]
        text=""
    elif style=="beginner":
        text="쉽게 말하면, "+text+"\n로그는 활동 기록이고 경보는 다시 살펴볼 신호입니다."
    elif style=="chronology":
        if pick=="경보":
            records=[r for r in d["timeline"] if "검토한" not in question or r["status"]!="open"]
            text=" → ".join(f"{brief.stamp(r['last_at'])} {r['title']}" for r in records[-6:]) or "최근 경보 중 조건에 맞는 기록이 없습니다."
        else:
            text=data["시간순"]
        text="오래된 순서부터 · "+text
    elif style in ("expert","detail","report") or pick==next(iter(data)):
        text=("조사 보고서\n" if style=="report" else "")+"\n".join(f"{k} · {v}" for k,v in data.items())
    return dict(format="table" if rows else "sentence" if style=="sentence" else "prose",text=text,rows=rows,
                limitation=limits,selected=[KEY],possible=why,recommendation=advice,focus=pick)


async def analyze(job, sources, model, question, window, history):
    from controller import grounded_answer as llm
    def snapshot():
        with sources.network.store.read() as db:
            return brief.project(db,sources.owner,window)
    start=time.perf_counter()
    job.status="reading"
    d=await asyncio.to_thread(snapshot)
    case=d.get("case")
    job.required=[KEY]
    job.plans=[[KEY]]
    same=[]
    for j in reversed(history):
        if not j.context or j.context.get("period")!=window or (j.answer or {}).get("hypothesis"):
            break
        same.insert(0,j.context)
    style=next((k for k,pattern in FORMATS if re.search(pattern,question)),"plain")
    answer=explain_local(d,question,style,same[-1]["focus"] if same else None)
    observation=brief.label(d)+"\n"+"\n".join(f"{k} · {v}" for k,v in facts(d).items())
    has_data=bool(case or d["current"]["events"] or d["current"]["minutes"] or d["kinds"] or d["inventory"][0]
                  or d["cases"] or d["sources"][0] or d["current"]["exclusions"]
                  or answer["focus"]=="별도 이력" and (d["uploaded"][0] or d["saved"]))
    refs=([dict(area="cases",id=case["id"],label="사건 기록")] if case else
          [dict(area="alerts",id=r["id"],label=r["title"]) for r in d["timeline"][-6:]])
    job.timings["reading"]=round((time.perf_counter()-start)*1000,1)
    job.steps=[dict(name=KEY,origin="required",status="done" if has_data else "held",source="monitoring",
                    scope=brief.label(d),count=1 if case else d["current"]["events"],summary=observation,
                    refs=refs,ms=job.timings["reading"])]
    job.status="writing"
    external=job.prompt.method=="openai"
    if not has_data:
        answer.update(text="선택한 기간에 자료가 없습니다. 모니터링 설정에서 로그 출처와 수집 상태를 확인하세요.",
                      rows=[],format="prose",missing=[KEY])
    elif external:
        # Only computed observations, a sanitized question and prior same-window model turns.
        # fit_context stops at an offline turn. Never skip over that privacy boundary.
        turns=same[-llm.MAX_PAIRS:]
        generated=await job.measured(llm.explain(model,question,{KEY:observation},turns,incident=True))
        prose=" ".join([generated["text"],*(c for row in generated["rows"] for c in row)])
        direction=re.search(r"(?:트래픽|송신량|송신).{0,12}(증가|감소)(?:했|하였|했습니다|한 것으로 확인)",prose)
        delta=d.get("delta")
        if (generated["selected"]!=[KEY] or
                direction and (not delta or (direction[1]=="증가")!=(delta>0)) or
                re.search(r"(?:탈취|침해|유출|해킹)(?:가|이|으로|을|를)?\s*(?:확인됐|확정|발생했|확인했|성공했)",prose)):
            raise HTTPException(502,"UNVERIFIED_ANSWER")
        answer.update(generated)
    answer.update(style=style,period=brief.label(d))
    if "case" not in d:
        answer["coverage"]=brief.missing(d)
    if case:
        answer.update(case_id=case["id"],case_revision=case["revision"])
    job.answer=answer
    job.context=dict(period=window,focus=answer["focus"],method=job.prompt.method,
                     context=dict(question=question,answer=answer["text"] or answer["rows"],limitation=answer["limitation"]))
    job.status="done" if has_data else "held"
