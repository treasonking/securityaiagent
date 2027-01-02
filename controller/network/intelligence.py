"""An explicitly bounded projection for the existing Job and grounded writer."""
import asyncio
import re
import secrets
import time

from fastapi import HTTPException
from controller.network import alerts, brief, cases, intent, periods, explanation, answer_engine as engine

KEY = "period_observation"
AUTO = re.compile(r"오늘.*(?:일이|변화|무슨|요약해 줘)|어제.*오늘|24\s*시간|7\s*일|일주일|처음.*장비|트래픽.*(?:이유|원인)|"
                  r"시간순|우선순위|현재 자료로|장비 메모|수집.*누락|인증 실패.*기록")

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
            "경보":(types or "경보 기록 없음")+f" · 기간과 무관한 현재 검토 대상 사건 {d.get('pending_count',len(d['pending']))}건",
            "시간순":events or "시각이 있는 기록 없음",
            "수집":f"등록한 출처 {d['sources'][0]}개, 현재 수집 설정 {d['sources'][1]}개, 오류 {d['sources'][2]}개 · "+brief.missing(d),
            "별도 이력":f"로그 분석 전체 {d['uploaded'][0]}건 · 경보 {d['uploaded'][1]}건 · 최근 저장 분석 {len(saved)}건 중 "
                        f"완료 {sum(r['status']=='done' for r in saved)}건. {group_notes} 기간 내 이벤트와 별개입니다."}


def explain_local(d,question,style,previous):
    data=facts(d)
    limits=("등록 당시의 경보 사본으로 실제 영향과 인과관계를 확인할 수 없습니다." if "case" in d else brief.missing(d))
    pick=next((k for k,pattern in (("송수신","트래픽|송수신|송신량"),("장비","장비|기기|자산|메모"),("수집","누락|수집|판단할 수 없"),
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


def _previous(history):
    if not history:
        return None
    last=history[-1]
    return last.snapshot if getattr(last,"snapshot",None) and not (last.answer or {}).get("hypothesis") else None


def routes(scope,q,history,frozen):
    if frozen or scope.period:
        return True
    if scope.monitoring or scope.runs or scope.analysis or scope.start or scope.end:
        return False
    if _previous(history) and (intent.CONTINUE.search(q) or re.search("설명|보고서|표로|근거|요약|그것|자세히|시간대|먼저 확인|알 수 없|수준으로",q)):
        return True
    # Retain the established live overview and rolling one-hour tools for their own screens.
    if re.fullmatch(r"오늘\s*발생한\s*경보를?\s*요약해줘[.?]?|최근\s*(?:한|1)\s*시간(?:의 네트워크 상태를 설명해줘| 동안 무엇이 변했어)[.?]?",q):
        return False
    return bool(AUTO.search(q) or re.search(
        r"로그(?:를|에 대해|에 관해)?\s*(?:설명|분석해)|주말|평일|월말|연말|주제|무슨 일|오늘|어제|그제|전날|이번\s*(주|달)|지난\s*(주|달)|최근\s*\d|지난\s*\d|[0-9](?:\s*월|\s*일|[./-]\d)|사건|요즘|며칠|이전 기간",q))


def choose(scope,question,history,*,now=None):
    """Compatibility for callers requesting a Window. An unresolved date is not executable."""
    if scope.monitoring:
        return None
    if scope.period:
        return scope.period
    now=int(time.time()) if now is None else now
    parsed=periods.parse(question,now)
    if parsed:
        if parsed.name in ("today","24h","week"):
            return brief.Window(period=parsed.name)
        a,b=parsed.bounds[:2]
        return brief.Window(period="custom",start=a,end=b)
    last=_previous(history)
    if last and intent.CONTINUE.search(question):
        return last["window"]
    if routes(scope,question,history,None):
        return brief.Window()
    return None


def hold(job,message,nature,choices=None):
    job.status="held"
    job.answer=dict(text=message,format="prose",rows=[],limitation="기간과 근거를 확정한 뒤 질문하세요.",
                    selected=[],choices=choices,clarification_required=True,nature=nature,delivery="clarify",
                    analysis_plan=dict(intent="clarify",requested_metrics=[],time_range=[],comparison_range=[],
                    selected_incident=None,requested_detail_level="plain",output_format="prose",
                    follow_up_context=False,clarification_required=True,nature=nature,source="local"))


def _bound(scope,raw,now,choice,last,meaning):
    selected=scope.period or brief.Window()
    if re.search(r"전과|전후|이전과 이후",raw) and re.search("사건|발생",raw):
        lengths=re.findall(r"(\d+)\s*분",raw)
        if not last or "case" not in last["data"] or len(lengths)!=1 or not 1<=int(lengths[0])<=1440:
            raise periods.Unclear("사건을 먼저 연 뒤 전후 각각 몇 분인지 지정하세요 (1~1440분).")
        if periods.parse(re.sub(r"\d+\s*분","",raw),now):
            raise periods.Unclear("사건 전후 비교와 별도 날짜 조회를 구분하세요.")
        start,end=last["data"]["start"],last["data"]["end"]
        length=int(lengths[0])*60
        if end+length>now+1:
            raise periods.Unclear("사건 이후 관측 시간이 부족합니다. 더 짧은 구간을 선택하세요.")
        window=brief.Window(nature=selected.nature)
        pair=periods.Interval("사건 전후",(end,end+length,start-length,start))
        if scope.period and not selected.case_id:
            screen=periods.screen(selected,now)
            if choice=="ask":
                return selected,None,None,{"screen":screen.public(),"question":pair.public()}
            if choice=="screen":
                return selected,screen,None,None
        meaning.follow_up_context=True
        meaning.requested_metrics=["alerts","logs","failures"]
        return window,pair,last["case_ref"],None
    parsed=periods.parse(raw,now)
    if parsed and last and last.get("case_ref") and "비슷" in raw:
        meaning.follow_up_context=True
    if selected.case_id and parsed:
        if not last or not last.get("case_ref") or not re.search(r"비슷|비교|전날",raw):
            raise periods.Unclear("선택한 사건은 등록 시점 기록입니다. 날짜 분석은 Overview에서 같은 자료 구분으로 시작하세요.")
        meaning.follow_up_context=True
    if selected.case_id and not parsed and not (last and last.get("similar") and meaning.follow_up_context):
        return selected,None,None,None
    ui=periods.screen(selected,now) if not selected.case_id else None
    if parsed and ui and scope.period and (ui.bounds[:2]!=parsed.bounds[:2] or parsed.name in ("중첩 비교","요일 비교")):
        if choice=="ask":
            return selected,None,None,{"screen":ui.public(),"question":parsed.public()}
        if choice=="screen":
            parsed=ui
    interval=parsed or ui
    case_ref=None
    ordinal=intent.ordinal(raw)
    if ordinal is not None:
        ordered=last["order"] if last else []
        if not 1<=ordinal<=len(ordered):
            raise periods.Unclear("직전 답변에 그 순서의 사건이 없습니다. 사건 목록부터 확인하세요.")
        case_ref=ordered[ordinal-1]
    elif last and meaning.follow_up_context:
        case_ref=None if "주제" in raw else last.get("case_ref")
    if not parsed and last and meaning.follow_up_context:
        interval=last["interval"] or ui
    if case_ref and not parsed and not (last and last.get("similar") and ordinal is None):
        return brief.Window(period="case",nature=selected.nature,case_id=case_ref["id"]),None,case_ref,None
    if re.search(r"전날|전일 대비",raw) and interval:
        from datetime import datetime,timedelta
        a,b,_,_=interval.bounds
        c,d=(int((datetime.fromtimestamp(t)-timedelta(days=1)).timestamp()) for t in (a,b))
        interval=periods.Interval(interval.name,(a,b,c,d))
    return brief.Window(nature=selected.nature),interval,case_ref,None


def _safe_snapshot(db,owner,window,interval,now):
    # Use one transaction for both periods, including the comparison alert count.
    d=brief.project(db,owner,window,now,interval=interval)
    if "case" in d:
        row=d["case"]
        # Free-form notes, histories and names never enter stored AI context.
        d["case"]={k:row[k] for k in ("id","kind","severity","status","revision","proof","linked","alert_id")}
        d["case"].update(note=bool(row["note"]),history=[None]*len(row["history"]))
    else:
        d["cases"]=[{k:r[k] for k in ("id","last_at","kind","status","severity")} for r in d["cases"][:300]]
        d["previous_alerts"]=db.execute(
            "SELECT count(*) FROM net_alerts WHERE nature=? AND last_at>=? AND last_at<?",
            (d["nature"],d["previous_start"],d["previous_end"])).fetchone()[0]
        d["pending_count"]=len(d["pending"])
        d["pending"]=d["pending"][:300]
    return d


def _order(d,meaning,reference):
    if "case" in d:
        return [dict(id=d["case"]["id"],kind=d["case"]["kind"])]
    rows=d["cases"]
    if reference:
        rows=[r for r in rows if r["kind"]==reference["kind"]]
    if meaning.intent=="priority":
        rows=[r for r in rows if r["severity"]=="high" and r["status"] not in ("normal","resolved")]
    if meaning.output_format=="chronology":
        rows=list(reversed(rows))
    return [dict(id=r["id"],kind=r["kind"],label=alerts.TYPES[r["kind"]][0]+" · "+
                 cases.LEVELS[r["severity"]]+" · "+cases.STATES[r["status"]]+" · "+brief.stamp(r["last_at"]))
            for r in rows[:10]]


def _numbers(d):
    if "case" in d:
        return dict(evidence=d["case"]["proof"]["count"],links=len(d["case"]["linked"]))
    cur,prev=d["current"],d["previous"]
    return dict(events=cur["events"],failures=cur["failures"],previous_events=prev["events"],
                previous_failures=prev["failures"],previous_alerts=d["previous_alerts"],alerts=sum(d["levels"].values()),devices=d["inventory"][3],
                gaps=d["gaps"],tx=cur["tx"],rx=cur["rx"],minutes=cur["minutes"],delta=d["delta"],
                failure_change=cur["failures"]-prev["failures"] if cur["events"] and prev["events"] else None)


def _compose(d,meaning,q,focus,reference,order):
    fmt=meaning.output_format
    style=fmt if fmt!="prose" else meaning.requested_detail_level
    answer=explain_local(d,q,style,focus)
    data=facts(d)
    metrics=_numbers(d)
    if "case" not in d and d["end"]-d["start"]!=d["previous_end"]-d["previous_start"]:
        lengths=[(d["end"]-a)/86400 for a in (d["start"],d["previous_start"])]
        metrics["per_day"]={key:[round(metrics[prefix+key]/span,4)
                                  for prefix,span in zip(("","previous_"),lengths)]
                             for key in ("events","failures","alerts")}
    if "case" in d:
        lead=data["사건"]
    else:
        lead=next((data[intent.TOPICS[k]] for k in meaning.requested_metrics if intent.TOPICS[k] in data),data["관측"])
    if fmt=="prose" and meaning.intent=="metrics" and meaning.requested_detail_level=="plain" and "case" not in d:
        if "failures" in meaning.requested_metrics:
            f=metrics["failures"]
            total=metrics["events"]
            answer["text"]=f"로그 {total}건에서 인증 실패 {f}건을 확인했습니다." if total else brief.summary(d)
            specified=re.search(r"(?<!\d)(\d+)\s*건",q)
            if specified and int(specified[1])!=f:
                answer["text"]+=" 질문에 적은 건수와 차이가 있습니다."
        elif "alerts" in meaning.requested_metrics and "incidents" not in meaning.requested_metrics:
            answer["text"]=f"관측된 경보는 {metrics['alerts']}건입니다. "+data["경보"]
            claim=re.search(r"(\d+)\s*건",q)
            if claim and int(claim[1])!=metrics["alerts"]:
                answer["text"]+=" 질문의 건수와 다릅니다."
        elif "incidents" in meaning.requested_metrics:
            answer["text"]=f"표시한 사건 {len(order)}건을 최근 관측부터 확인하세요. 첫 항목은 {order[0]['label']}입니다." if order else "선택한 기간에 등록된 사건이 없습니다."
        elif meaning.requested_metrics==["logs"] and re.search(r"건수|몇\s*건|몇\s*개|개수",q):
            answer["text"]=brief.summary(d)
        elif meaning.requested_metrics==["devices"]:
            answer["text"]=data["장비"]
    if "case" not in d and meaning.requested_detail_level=="beginner" and fmt=="prose" and (
            "failures" in meaning.requested_metrics and "alerts" not in meaning.requested_metrics
            and answer["focus"] in ("시간순","관측")):
        answer["text"]=(f"저장된 활동 기록 {metrics['events']}건 중 인증 실패 {metrics['failures']}건을 찾았어요. "
                        "로그인을 시도했지만 확인을 통과하지 못했다는 뜻이에요. 누가 시도했는지는 알 수 없어요.")
    if "case" not in d and fmt=="prose":
        if meaning.intent=="limits":
            boundary=("누가 로그인을 시도했는지, 계정 소유자가 맞는지는 인증 결과만으로 알 수 없습니다."
                      if "failures" in meaning.requested_metrics else
                      "수집되지 않은 시간과 출처에 대해서는 발생 여부를 판단할 수 없습니다.")
            answer["text"]=boundary+"\n"+data["수집"]
        elif meaning.intent=="metrics" and meaning.requested_metrics==["logs"] and re.search(r"없|한 건|[0-9]+건",q):
            answer["text"]=brief.summary(d)+" 기록의 유무는 수집한 출처에 한정됩니다."
        elif meaning.requested_detail_level=="detail" and "alerts" in meaning.requested_metrics:
            answer["text"]="경보 유형별 건수와 최근 순서\n"+data["경보"]+"\n"+data["시간순"]+"\n"+data["수집"]
    if meaning.intent=="priority":
        high=d.get("levels",{}).get("high",0)
        if "case" not in d:
            lead=f"높은 중요도의 경보 {high}건입니다. 미종결 중요 사건은 아래 순서로 확인하세요." if order else f"높은 중요도의 경보 {high}건입니다. 표시 범위에서 추가 검토할 중요 사건은 없습니다."
            answer["text"]=lead
    if "case" not in d and (meaning.intent=="compare" or "비교" in q):
        comparisons=[]
        for key,label in (("failures","인증 실패"),("logs","관측 로그"),("alerts","경보")):
            if key not in meaning.requested_metrics:
                continue
            field="events" if key=="logs" else key
            current,prior=metrics[field],metrics["previous_"+field]
            comparison=f"{label} · 현재 {current}건, 비교 {prior}건"
            if "per_day" in metrics:
                left,right=metrics["per_day"][field]
                comparison+=f" · 일평균 {left:g}건, 비교 일평균 {right:g}건"
                if d["end"]==d["previous_end"]:
                    comparison+=" (같은 종료 시각, 기간 중첩)"
            elif not metrics["events"] or not metrics["previous_events"]:
                comparison+=". 어느 한쪽에 로그가 없어 실제 증감은 판단할 수 없습니다."
            else:
                change=current-prior
                comparison+=f" ({change:+d}건)" if change else " (동일)"
            comparisons.append(comparison)
        if comparisons:
            if fmt=="prose":
                answer["text"]="\n".join(comparisons)
            if fmt=="table":
                answer["rows"].extend(["두 구간 비교",line] for line in comparisons)
    if reference and "case" not in d:
        label=alerts.TYPES[reference["kind"]][0]
        count=sum(x["count"] for x in d["kinds"] if x["kind"]==reference["kind"])
        lead=f"비교할 유형은 ‘{label}’입니다. 선택 구간에서 같은 유형의 경보 {count}건을 찾았습니다."
        if not count and not d["current"]["events"]:
            lead+=" 로그가 없어 실제 발생 여부는 판단할 수 없습니다."
        lead+=" 유형이 같아도 같은 원인이나 동일 인물이라고 볼 수 없습니다."
        if meaning.requested_detail_level=="beginner":
            lead=f"앞서 본 것과 같은 종류의 알림이 {count}건 있었어요. 같은 사람이 한 일인지는 알 수 없어요."
        if fmt=="table":
            answer["rows"].insert(0,["선택한 사건과 비교",lead])
        elif fmt in ("prose","report"):
            answer["text"]=lead+"\n"+answer["text"].removeprefix("조사 보고서\n")
    if (meaning.intent=="causes" or re.search("왜|판단 이유",q)) and fmt=="prose":
        answer["text"]="판단에 사용한 기록은 다음과 같습니다.\n"+lead+"\n관측된 순서와 변화만으로 원인을 확정할 수 없습니다."
    if meaning.intent=="evidence" or re.search("근거만|증거만|실제 근거|근거를 보여",q):
        if "case" in d and fmt=="prose":
            lead=data["사건"]+"\n근거 시각 · "+data["시간순"]
        answer.update(text=lead if fmt!="table" else "",possible="",recommendation="")
    if "case" not in d and "logs" in meaning.requested_metrics and metrics["events"]:
        total, failed = metrics["events"], metrics["failures"]
        share = round(100 * failed / total, 2)
        if fmt=="prose" and meaning.intent in ("overview","explain") and "failures" in meaning.requested_metrics:
            if style=="beginner":
                answer.update(text=f"컴퓨터가 남긴 활동 기록 {total}건 중 인증 실패 {failed}건이 있어요. 로그인 확인을 통과하지 못한 기록이에요. "
                              "본인이 다시 시도했는지는 로그인 시각과 본인 활동을 대조해야 알 수 있어요.")
            elif style=="expert" and "alerts" in meaning.requested_metrics:
                answer.update(text=f"관측 로그 {total}건 중 인증 실패 {failed}건으로 전체 로그 중 비중은 {share:g}%입니다. "
                              f"경보 {metrics['alerts']}건은 마지막 관측 시각 기준으로 집계했습니다. "
                              "분모에는 로그인 외 활동도 들어갈 수 있어 로그인 시도별 실패율로 해석할 수 없습니다.")
            elif "alerts" in meaning.requested_metrics and re.search("로그.*설명",q):
                answer.update(text=f"관측 로그 {total}건 중 인증 실패는 {failed}건입니다. "
                              f"같은 구간에 경보가 {metrics['alerts']}건 있습니다. 경보와 로그는 따로 집계합니다.")
        if meaning.intent=="causes" and "failures" in meaning.requested_metrics and fmt=="prose":
            answer.update(text=f"인증 결과가 실패인 기록을 세었습니다. 관측 로그 {total}건 중 {failed}건으로 비중은 {share:g}%입니다. "
                          "실패 이유나 접속자의 신원은 이 집계만으로 확인할 수 없습니다.",possible="")
        if meaning.intent=="evidence" and fmt=="table":
            evidence=[]
            evidence.append(["관측 로그",f"{total}건"])
            if "failures" in meaning.requested_metrics:
                evidence.append(["인증 실패",f"{failed}건"])
                evidence.extend(["실패 시각",brief.stamp(e["at"])] for e in reversed(d["auth_failures"][:6]))
            if "alerts" in meaning.requested_metrics:
                evidence.append(["경보",f"{metrics['alerts']}건"])
            if len(evidence)>=2:
                answer.update(rows=evidence)
    if meaning.intent=="priority" and "case" not in d and fmt=="prose" and "먼저 확인" in q:
        answer.update(text=lead+" "+brief.advice(d), possible="",recommendation="")
    if fmt=="three":
        answer.update(text="\n".join([lead.split(" · ")[0].splitlines()[0],answer["limitation"].split(" · ")[0],
                                        brief.advice(d).split(" → ")[0]]),rows=[],format="prose")
    if fmt=="chronology" and "failures" in meaning.requested_metrics and "case" not in d:
        answer["text"]=(f"인증 실패 {metrics['failures']}건 중 최근 {len(d['auth_failures'])}건을 오래된 순서로 표시합니다.\n"+
            "\n".join(brief.stamp(e["at"])+" · 인증 실패" for e in reversed(d["auth_failures"]))
            if d["auth_failures"] else "인증 실패 기록이 없습니다. 수집 범위를 확인하세요.")
    if fmt=="report":
        answer["text"]=("조사 보고서\n"+answer["text"].removeprefix("조사 보고서\n")+
                        "\n판단 한계 · "+answer["limitation"]+"\n권장 확인 · "+brief.advice(d))
    answer.update(style=style,observations=metrics)
    return answer


def local_now():
    return int(time.time())


async def analyze(job,sources,model,question,scope,history):
    from controller import grounded_answer as llm
    start=time.perf_counter()
    raw=intent.normalize(job.prompt.question)
    now=local_now()
    last=_previous(history)
    nature=scope.period.nature if scope.period else "actual"
    if last and last["data"]["nature"]!=nature:
        last=None
    previous=last["meaning"] if last else None
    meaning=intent.infer(raw,previous)
    source="local"
    if re.search(r"실제 자료|합성 자료",raw) and ("실제 자료" if nature=="synthetic" else "합성 자료") in raw:
        return hold(job,"자료 종류를 자동으로 전환하지 않습니다. Overview에서 직접 선택하세요.",nature)
    if meaning.clarification_required:
        return hold(job,"분석할 주제나 대상이 모호합니다. 기간과 지표를 구체적으로 입력하세요.",nature)
    try:
        if job.frozen:
            last=job.frozen
            meaning.intent="explain"
            window,interval,reference=(last[k] for k in ("window","interval","case_ref"))
            meaning.requested_metrics=last["meaning"]["requested_metrics"]
            meaning.follow_up_context=True
            if not any(re.search(pattern,raw) for _,pattern in intent.STYLES):
                meaning.requested_detail_level=last["meaning"]["requested_detail_level"]
            source="snapshot"
        else:
            window,interval,reference,choices=_bound(scope,raw,now,job.period_choice,last,meaning)
            if choices:
                return hold(job,"화면과 질문의 기간이 다릅니다. 적용할 기간을 선택하세요.",nature,choices)
    except periods.Unclear as exc:
        return hold(job,str(exc),nature)
    job.status="reading"
    def read():
        with sources.network.store.read() as db:
            return _safe_snapshot(db,sources.owner,window,interval,now)
    reuse=bool(job.frozen or (last and meaning.follow_up_context and window==last["window"]
                              and interval==last["interval"]))
    d=last["data"] if reuse else await asyncio.to_thread(read)
    case=d.get("case")
    if case:
        reference=dict(id=case["id"],kind=case["kind"])
    external=job.prompt.method=="openai"
    has_data=bool(case or d["current"]["events"] or d["current"]["minutes"] or d["kinds"] or
                  d["cases"] or d["current"]["exclusions"] or
                  "devices" in meaning.requested_metrics and d["inventory"][0] or
                  "collection" in meaning.requested_metrics and d["sources"][0] and not
                  set(meaning.requested_metrics).intersection({"logs","failures","alerts","incidents","traffic"}) or
                  "saved" in meaning.requested_metrics and (d["uploaded"][0] or d["saved"]))
    job.timings["reading"]=round((time.perf_counter()-start)*1000,1)
    same=[]
    for j in reversed(history):
        snap=j.snapshot
        if not snap or snap["window"]!=window or snap["data"]["nature"]!=nature or (j.answer or {}).get("hypothesis"):
            break
        prior=snap["interval"]
        if prior!=interval and (not prior or not interval or prior.name!=interval.name or
                                prior.name not in ("today","24h","week") or
                                (prior.name=="today" and prior.bounds[0]!=interval.bounds[0])):
            break
        same.insert(0,j.context)
    glossary = []
    if intent.GLOSSARY.search(raw) and meaning.follow_up_context and reuse:
        glossary = last.get("terms", [])[:4]
        if not glossary:
            return hold(job, "직전 답변에서 풀이할 용어를 확인하지 못했습니다. 궁금한 용어를 지정하세요.",nature)
    if external and has_data and not glossary and not job.frozen and intent.semantic_needed(question):
        job.status="planning"
        # A confirmed comparison may move to another day. Pass only the previous
        # enum choices, never earlier prose, identifiers, measurements or user notes.
        prior=previous if last and history[-1].context.get("method")=="openai" and (
            same or meaning.follow_up_context and reference) else None
        meaning=await job.measured(intent.semantic(model,question,meaning,prior))
        if meaning.clarification_required:
            return hold(job,"질문에서 확인할 대상을 특정하지 못했습니다. 원하는 지표를 지정하세요.",nature)
        source="model"
    if case:
        meaning.requested_metrics=["incidents"]
        meaning.intent="incident"
    if interval and interval.name in ("요일 비교","중첩 비교","사건 전후"):
        meaning.intent="compare"
        if interval.name=="사건 전후":
            meaning.requested_metrics=["alerts","logs","failures"]
    if reference and not case:
        meaning.intent="compare"
        if "incidents" not in meaning.requested_metrics:
            meaning.requested_metrics.append("incidents")
    ranges=interval.public() if interval else dict(time_range=[brief.stamp(d["start"]),brief.stamp(d["end"])],comparison_range=[])
    plan=intent.AnalysisPlan(**meaning.model_dump(),**ranges,selected_incident=reference["id"] if reference else None,
                             nature=nature,source=source,glossary=glossary)
    ordered=_order(d,meaning,reference)
    if job.frozen:
        ordered=last["order"]
    rows=[] if case else ordered
    focus=last["focus"] if last and meaning.follow_up_context else None
    answer=_compose(d,meaning,raw,focus,reference,ordered)
    if glossary:
        definitions = [explanation.DEFINITIONS[m] for m in glossary]
        answer.update(text="\n".join(term+" · "+options[0] for term,options in definitions),
                      possible="",recommendation="",rows=[],format="prose")
    cards=facts(d)
    if not case and d["current"]["events"] and {"logs","failures"} <= set(meaning.requested_metrics):
        share = round(100*d["current"]["failures"]/d["current"]["events"],2)
        cards["전체 로그 중 인증 실패 비중"] = f"{share:g}%"
    if interval and interval.name=="사건 전후":
        cards["사건 전후"]="현재는 마지막 관측 이후, 비교는 최초 관측 이전입니다. 사건 구간 제외."
        if answer["text"]:
            answer["text"]=cards["사건 전후"]+"\n"+answer["text"]
    if interval:
        cards["비교 경보"]=f"마지막 관측 기준 비교 구간 {d['previous_alerts']}건"
        cards["비교 구간"]=" ~ ".join(ranges["comparison_range"])+" 미만"
    if rows:
        cards["사건 순서"]=" / ".join(row["label"] for row in rows)
    if reference and not case:
        cards["비교 유형"]=alerts.TYPES[reference["kind"]][0]
    if "per_day" in answer["observations"]:
        for key,label in (("events","관측 로그"),("failures","인증 실패"),("alerts","경보")):
            a,b=answer["observations"]["per_day"][key]
            cards[label+" 일평균"]=f"{a:g}건, 비교 일평균 {b:g}건" + (" · 구간 중첩" if d["end"]==d["previous_end"] else "")
    elif answer["observations"].get("failure_change") is not None:
        cards["인증 실패 차이"]=f"{answer['observations']['failure_change']:+d}건"
    if not case and d["current"]["events"] and d["previous"]["events"]:
        cards["관측 수 차이"]=(
            f"경보 {sum(d['levels'].values())-d['previous_alerts']:+d}건 · "
            f"로그 {d['current']['events']-d['previous']['events']:+d}건")
    observation=brief.label(d)+"\n"+"\n".join(f"{k} · {v}" for k,v in cards.items())
    refs=[dict(area="cases",id=r["id"],label=r.get("label","사건 기록")) for r in ordered]
    if reference and not case and all(r["id"]!=reference["id"] for r in refs):
        refs.insert(0,dict(area="cases",id=reference["id"],label="비교 기준 사건"))
    if not case:
        refs.extend(dict(area="alerts",id=r["id"],label=r["title"]) for r in d["timeline"][-6:])
    job.required=[KEY]
    job.plans=[[KEY]]
    job.steps=[dict(name=KEY,origin="required",status="done" if has_data else "held",source="monitoring",
                    scope=brief.label(d),count=1 if case else d["current"]["events"],summary=observation,refs=refs,ms=job.timings["reading"])]
    job.status="writing"
    if "case" not in d and not d["current"]["minutes"] and "traffic" in meaning.requested_metrics:
        answer["limitation"]=brief.traffic(d)+" "+answer["limitation"]
    namespace=last["namespace"] if reuse else secrets.token_hex(5)
    catalog=engine.project(d,plan.model_dump(),namespace=namespace)
    offers=engine.menu(catalog,plan.model_dump(),question)
    answer.update(delivery="server",fact_catalog=[f.visible() for f in offers])
    problem=None
    if not has_data:
        answer.update(text="선택한 기간에 자료가 없습니다. 해당 범위에서 분석할 로그나 관측 표본을 찾지 못했습니다. 로그 출처와 수집 상태를 확인하세요.",
                      possible="",rows=[],format="prose",missing=[KEY],delivery="insufficient")
    elif external and offers:
        turns=[] if job.frozen else same[-llm.MAX_PAIRS:]
        safe_plan=meaning.model_dump()
        safe_plan["glossary"] = glossary
        safe_plan["selected_incident"]=bool(reference)
        # The external writer gets only approved measurements and the two
        # labeled windows. It cannot see event IDs, device names or notes.
        period=brief.label(d)
        if plan.comparison_range:
            period+=" / 비교 구간 "+" ~ ".join(plan.comparison_range)+" 미만"
        try:
            job.writer_attempted=True
            generated=await job.measured(llm.explain(model,question,{KEY:period},turns,
                incident=True,analysis=safe_plan,catalog=catalog,offers=offers))
            if not generated["limitation"]:
                generated["limitation"]=answer["limitation"]
            answer.update(generated,possible="",recommendation="")
        except (HTTPException,TimeoutError) as exc:
            problem=exc if isinstance(exc,HTTPException) else HTTPException(504,"OPENAI_TIMEOUT")
    answer.update(period=brief.label(d),analysis_plan=plan.model_dump(),incidents=rows)
    if not case:
        answer["evidence_events"]=[{"at":brief.stamp(r["at"]),"id":r["id"]} for r in
            (reversed(d["auth_failures"]) if "failures" in meaning.requested_metrics else d["logs"])]
    else:
        answer["evidence_events"]=[{"at":brief.stamp(r["at"]),"id":r["event"]}
                                   for r in case["proof"]["events"] if "at" in r and "event" in r]
    if case:
        answer.update(case_id=case["id"],case_revision=case["revision"])
    else:
        answer["coverage"]=brief.missing(d)
    if problem:
        answer.update(delivery="server" if problem.detail=="UNVERIFIED_ANSWER" else "api_error",
                      possible="",recommendation="")
        job.verified_observation=answer
    else:
        job.answer=answer
    visible = "\n".join([answer["text"], *(cell for row in answer["rows"] for cell in row)])
    terms = explanation.glossary(visible)
    job.snapshot=dict(question=question,namespace=namespace,terms=terms,data=d,window=window,interval=interval,case_ref=reference,order=ordered,focus=answer["focus"],
                      meaning=meaning.model_dump(),similar=bool(reference and not case))
    job.context=dict(period=window,focus=answer["focus"],method=job.prompt.method,
                     context=dict(question=question,answer=answer["text"] or answer["rows"],limitation=answer["limitation"]))
    if problem:
        # Keep the snapshot for explicit rephrases and follow-ups, never the
        # rejected language. A failure stays failed, including in benchmarks.
        job.context["context"].update(answer="",limitation="")
        raise problem
    job.status="done" if has_data else "held"
