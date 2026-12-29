"""Project structured facts only. Free-form names, notes, addresses and model prose stay local."""
from typing import Literal

from fastapi import Depends, Response
from controller import security_report
from controller.network import alerts, brief, cases


class Export(cases.Strict):
    window: brief.Window
    format: Literal["md","html","pdf"]
    audience: Literal["general","expert"]


def parts(d, expert):
    incident=d.get("case")
    items=[incident] if incident else d["cases"]
    sections=[("분석 기간",[brief.label(d), "전문가용" if expert else "일반인용"])]
    if incident:
        intro=[f"{alerts.TYPES[incident['kind']][0]} · 상태 {cases.STATES[incident['status']]}",
               f"연결한 사건 {len(incident['linked'])}건 · 사용자 연결은 인과관계를 증명하지 않습니다."]
        changes=[f"{brief.stamp(r['at'])} · {r['action']} · 버전 {r['revision']}" for r in reversed(incident["history"])]
        loss=["등록 시점의 경보 사본입니다. 수집의 완전성과 다른 시간의 상태는 확인할 수 없습니다."]
        chronology=[f"{brief.stamp(e['at'])} · 경보 근거 {e.get('event','시각 기록')}"
                    for e in sorted(incident["proof"]["events"],key=lambda e:e.get("at",0)) if "at" in e]
        if incident["proof"]["count"]>len(chronology):
            loss.append(f"전체 근거 {incident['proof']['count']}건 중 {len(chronology)}건만 보관되어 있습니다.")
    else:
        intro=[brief.summary(d),brief.traffic(d)]
        changes=[f"비교 기간 {brief.stamp(d['previous_start'])} ~ {brief.stamp(d['previous_end'])} 미만",
                 f"선택 자료에 처음 나타난 장비 {d['inventory'][3]}대",
                 *[f"{k['title']} {k['count']}건 · 미검토 {k['open']}건" for k in d["kinds"]]]
        chronology=[f"{brief.stamp(r['last_at'])} · {r['title']} · {r['id']}" for r in d["timeline"]]
        loss=[brief.missing(d),"시간순 경보는 최근 100건까지, 마지막 관측 시각으로 분류했습니다."]
        if expert:
            changes.append("주 연결의 저장된 분만 비교하며 두 구간에 각각 5분 이상 필요합니다.")
    sections.extend([("요약",intro),("주요 변화",changes)])
    descriptions=[]
    for item in items:
        proof=item["proof"]
        descriptions.append(f"{item['id']} · {alerts.TYPES[item['kind']][0]} · {cases.LEVELS[item['severity']]} · "
                            f"{cases.STATES[item['status']]} · {brief.stamp(item['first_at'])} ~ {brief.stamp(item['last_at'])}")
        descriptions.append(f"경보 {item['alert_id']} · 등록 시 근거 {proof['count']}건")
        if expert:
            descriptions.append(f"유형 {item['kind']} · 반복 {proof['repeats']}회 · "
                                + "근거 번호 " + (", ".join(str(e["event"]) for e in proof["events"] if "event" in e) or "상태 관측"))
    sections.extend([("사건과 관련 근거",descriptions or ["등록된 사건이 없습니다."]),
                     ("시간순 기록",chronology or ["보관된 시간순 근거가 없습니다."]),
                     ("확인된 영향",["관측과 검토 기록에 한정됩니다. 실제 피해나 계정 탈취는 확인할 수 없습니다."]),
                     ("권장 확인사항",[brief.advice(d)]),
                     ("분석 한계와 누락",loss+["자유 입력 내용과 식별 가능한 장비 정보는 내보내지 않습니다."])])
    return sections


def attach(router,network,owner,write_owner):
    @router.post("/brief")
    def dashboard(window: brief.Window, user: str=Depends(write_owner)):
        with network.store.read() as db:
            result=brief.project(db,user,window)
        result["running"]=network.monitor.alive
        result["failures"]=network.monitor.failures
        return result

    @router.post("/brief/report")
    def export(req: Export, user: str=Depends(write_owner)):
        with network.store.read() as db:
            data=brief.project(db,user,req.window)
        media={"md":"text/markdown","pdf":"application/pdf","html":"text/html"}
        title={"today":"일간 네트워크 요약","week":"주간 보안 분석","case":"개별 사건 분석",
               "custom":"지정 기간 분석","24h":"최근 24시간 요약"}[req.window.period]
        body=security_report.render(parts(data,req.audience=="expert"),req.format,heading=title)
        return Response(body,media_type=media[req.format],headers={
            "Content-Disposition":f'attachment; filename="securitylab-{req.window.period}.{req.format}"'})
