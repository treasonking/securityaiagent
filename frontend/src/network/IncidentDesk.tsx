import { Answer, api, type Controls, type Saved } from "../ControlCenter";
import { useEffect, useState } from "react";
import { net, usePoll, type Nature, natureName } from "./data";
import { when, bytes } from "./net.js";
import { writeHeaders } from "../api";
import type { Go } from "./Network";
import { levels, states, periods, orderedTimeline, reportWindow, type Period } from "./period.js";
import "./incident.css";

export type AskPeriod=(period:Period,question:string)=>void;
type Item={id:string;title:string;status:keyof typeof states;severity:keyof typeof levels;nature:Nature;last_at:number;alert_id:string};
type Detail=Item & {asset_id?:string;source_id?:string;description:string;first_at:number;note:string;revision:number;
  proof:{count:number;events:{event?:number;at:number}[]};summary?:string;
  suggested:{id:string;reasons:string[]}[];linked:string[];
  history:{revision:number;action:string;changes:Record<string,unknown>;at:number}[]};
type DeskProps={go:Go;ask:AskPeriod};

export function ExportBar({period}:{period:Period}){
  const [audience,set]=useState("general");
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  async function save(format:string){
    lock(true);fail("");
    try{
      const res=await fetch("/api/offline-logs/network/brief/report",{method:"POST",headers:writeHeaders(),
        body:JSON.stringify({window:period,format,audience}),cache:"no-store"});
      if(!res.ok)throw Error();
      const link=document.createElement("a");
      const url=URL.createObjectURL(await res.blob());
      link.href=url;link.download="securitylab-"+period.period+"."+format;link.click();
      setTimeout(()=>URL.revokeObjectURL(url),10000);
    }catch{fail("보고서 생성 실패 · 로그인 상태와 기간, PDF의 경우 한글 글꼴을 확인하세요.");}
    finally{lock(false);}
  }
  return <div className="inc-actions"><b>보고서</b>
    <select aria-label="보고서 독자" value={audience} onChange={e=>set(e.target.value)}>
      <option value="general">일반인용</option><option value="expert">전문가용</option></select>
    {["md","html","pdf"].map(f=><button key={f} disabled={busy} onClick={()=>void save(f)}>{f==="md"?"Markdown":f.toUpperCase()} ↓</button>)}
    {error&&<p role="alert">{error}</p>}
  </div>;
}

function Card({item,others,go,ask,update}:{item:Detail;others:Item[];update:()=>void}&DeskProps){
  const [draft,change]=useState({title:item.title,description:item.description,severity:item.severity,
                                  status:item.status,note:item.note});
  const [busy,lock]=useState(false);
  const [message,notify]=useState("");
  const [other,choose]=useState("");
  const dirty=Object.entries(draft).some(([k,v])=>item[k as keyof Detail]!==v);
  const title=(id:string)=>others.find(v=>v.id===id)?.title||id;
  async function submit(action:string,body:unknown){
    lock(true);notify("");
    try{
      await net("/cases/"+item.id+"/"+action,body);
      update();
    }catch(e){notify(e instanceof Error?e.message:"저장 실패 · 최신 기록을 다시 확인하세요.");}
    finally{lock(false);}
  }
  function link(id:string,linked:boolean){void submit("link",{revision:item.revision,other:id,linked});}
  const period:Period={period:"case",nature:item.nature,case_id:item.id};
  return <article className="ws-card inc-editor">
    <div className="ws-line"><h2>{item.title}</h2><small>{natureName[item.nature]} · 버전 {item.revision}</small></div>
    <code>{item.id}</code><p>첫 관측 {when(item.first_at)}　마지막 {when(item.last_at)}</p>
    <div className="inc-actions">
      <button onClick={()=>go("alerts",item.alert_id)}>경보 {item.alert_id.slice(-7)} ↗</button>
      {item.asset_id&&<button onClick={()=>go("assets",item.asset_id)}>장비 {item.asset_id.slice(-7)} ↗</button>}
      <details><summary>등록한 근거 {item.proof.count}건</summary>
        {item.proof.events.map((e,i)=><p key={i}>{when(e.at)} · {e.event ? "이벤트 #"+e.event : "상태 기록"}</p>)}
        <small>등록 시점 사본 · 최대 20건</small></details>
    </div>
    <fieldset disabled={busy}>
      <label>제목<input maxLength={100} value={draft.title} onChange={e=>change({...draft,title:e.target.value})}/></label>
      <div className="inc-actions">
        <label>상태<select value={draft.status} onChange={e=>change({...draft,status:e.target.value as Item["status"]})}>
          {Object.entries(states).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>중요도<select value={draft.severity} onChange={e=>change({...draft,severity:e.target.value as Item["severity"]})}>
          {Object.entries(levels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      </div>
      <label>설명<textarea rows={2} maxLength={2000} value={draft.description} onChange={e=>change({...draft,description:e.target.value})}/></label>
      <label>분석 메모 · 로컬 전용<textarea rows={3} maxLength={3000} value={draft.note} onChange={e=>change({...draft,note:e.target.value})}/></label>
      <button disabled={!dirty||!draft.title.trim()} className="ws-primary" onClick={()=>void submit("edit",{...draft,revision:item.revision})}>변경 저장</button>
      {dirty&&<small> 연결과 AI 분석 전 변경을 저장하세요.</small>}
    </fieldset>
    {message&&<p role="alert">{message} <button onClick={update}>다시 열기</button></p>}
    <h3>연관 사건</h3><small>관측 시각과 장비 또는 출처가 겹칩니다. 인과관계는 확인되지 않았습니다.</small>
    {item.linked.map(k=><p key={k}><button onClick={()=>go("cases",k)}>{title(k)} ↗</button>
      <button disabled={dirty||busy} onClick={()=>link(k,false)}>분리</button></p>)}
    {item.suggested.filter(x=>!item.linked.includes(x.id)).map(x=><p key={x.id}>{title(x.id)} · {x.reasons.join(" / ")}
      <button disabled={dirty||busy} onClick={()=>link(x.id,true)}>후보 연결</button></p>)}
    <div className="inc-actions"><select aria-label="직접 연결할 사건" value={other} onChange={e=>choose(e.target.value)}>
      <option value="">직접 선택</option>{others.filter(x=>x.id!==item.id&&x.nature===item.nature&&!item.linked.includes(x.id))
        .map(x=><option key={x.id} value={x.id}>{x.title} · {x.id.slice(-7)}</option>)}</select>
      <button disabled={busy||dirty||!other} onClick={()=>link(other,true)}>연결</button></div>
    <h3>AI 요약</h3>
    {item.summary&&<small>저장 시점의 요약입니다. 이후 변경은 반영하지 않습니다.</small>}
    <p className="inc-text">{item.summary||"저장한 요약이 없습니다. AI에서 검토 후 결과 저장을 누르세요."}</p>
    <button disabled={dirty||busy} onClick={()=>ask(period,"이 사건의 관측과 판단 한계를 요약해줘.")}>AI에서 이 사건 분석 ↗</button>
    <details><summary>변경 이력 {item.history.length}건</summary>
      {item.history.map(r=><p key={r.revision}>{when(r.at)} · {r.action} · {Object.entries(r.changes).map(([k,v])=>k+" "+(Array.isArray(v)?v.join(" → "):String(v))).join(" / ")}</p>)}
    </details>
    <ExportBar period={period}/>
  </article>;
}

export function IncidentDesk({focus,go,ask}:DeskProps&{focus?:string}){
  const list=usePoll<Item[]>("/cases",0);
  const key=focus||list.data?.[0]?.id;
  const detail=usePoll<Detail>(key?"/cases/"+key:null,0);
  const refresh=()=>{list.reload();detail.reload();};
  return <section className="ws-stack">
    <div className="ws-line"><h2>사건 관리</h2><button onClick={refresh}>최신 기록 조회</button></div>
    {(list.error||detail.error)&&<p role="alert">{list.error||detail.error}</p>}
    {!list.data?.length?<section className="ws-card"><p>등록된 사건이 없습니다. 경보를 검토하고 사건으로 등록하세요.</p>
      <button onClick={()=>go("alerts")}>경보 열기 →</button></section>:
    <div className="net-split"><div className="ws-card"><div className="net-list">{list.data.map(r=>
      <button key={r.id} aria-pressed={r.id===key} onClick={()=>go("cases",r.id)}><b>{r.title}</b>
        <span>{levels[r.severity]} · {states[r.status]} · {natureName[r.nature]}</span>
        <small>{when(r.last_at)} · {r.id.slice(-7)}</small></button>)}</div></div>
      {detail.data?.id===key&&detail.data&&<Card key={key+":"+detail.data.revision} item={detail.data} others={list.data} update={refresh} ask={ask} go={go}/>}
    </div>}
  </section>;
}

type Traffic={tx:number|null;rx:number|null;minutes:number;events:number;failures:number;exclusions:number};
type Brief={
  start:number;end:number;previous_start:number;previous_end:number;current:Traffic;previous:Traffic;delta:number|null;
  inventory:number[];sources:number[];running:boolean;failures:number;levels:Record<keyof typeof levels,number>;
  gaps:number;pending:Item[];reviews:number;cases:Item[];
  first_seen:{id:string;at:number}[];auth_failures:{id:number;at:number}[];
  timeline:{id:string;title:string;last_at:number;status:string;severity:keyof typeof levels}[];
  saved:{id:string;created_at:string;status:string;method:string;reads:number}[];
  logs:{at:number;id:number;label:string}[];
};

type Filters={period:Period;set:(v:Period)=>void;dates:string[];change:(v:string[])=>void};
type Metric="pending"|"first_seen"|"auth_failures"|keyof typeof levels;
export function Dashboard({ask,go,period,set,dates,change}:DeskProps&Filters){
  const [saved,select]=useState<Saved>();
  const [savedError,notice]=useState("");
  const [fetching,waiting]=useState(false);
  async function showSaved(id:string){
    waiting(true);notice("");select(undefined);
    try{
      const controls=await api<Controls>("controls");
      const row=controls.saved.find(r=>r.id===id);
      if(row?.answer)select(row);
      else notice("최근 이력에서 이 답변을 찾을 수 없습니다. 다시 집계해 주세요.");
    }catch{notice("저장된 답변을 열지 못했습니다.");}
    finally{waiting(false);}
  }
  const [detail,open]=useState<Metric>();
  const [problem,fail]=useState("");
  const [revision,reload]=useState(0);
  const [data,show]=useState<Brief>();
  useEffect(()=>{
    let live=true;
    show(undefined);fail("");open(undefined);
    const body=reportWindow(period,dates);
    if(!body){fail("시작과 종료 시각을 지정하세요. 최대 90일까지 조회할 수 있습니다.");return;}
    void net<Brief>("/brief",body).then(v=>{if(live)show(v);}).catch(e=>{if(live)fail(e.message);});
    return ()=>{live=false;};
  },[revision,period,dates]);
  const range=reportWindow(period,dates);
  const d=data;
  return <section className="ws-card inc-hub">
    <div className="ws-line"><h2>네트워크와 사건</h2><button onClick={()=>reload(n=>n+1)}>다시 집계</button></div>
    <div className="inc-actions">
      {Object.entries(periods).map(([k,label])=><button key={k} aria-pressed={period.period===k}
        onClick={()=>set({...period,period:k as Period["period"]})}>{label}</button>)}
      <select aria-label="자료 종류" value={period.nature} onChange={e=>set({...period,nature:e.target.value as Nature})}>
        <option value="actual">실제 자료</option><option value="synthetic">합성 자료</option></select>
    </div>
    {period.period==="custom"&&<div className="inc-actions">{["시작","종료"].map((s,i)=>
      <label key={i}>{s}<input type="datetime-local" value={dates[i]} onChange={e=>change(dates.map((v,n)=>n===i?e.target.value:v))}/></label>)}</div>}
    {problem&&<p role="alert">{problem}</p>}
    {d&&range&&<>
      <small>관측 {when(d.start)} ~ {when(d.end)} 미만 · 비교 {when(d.previous_start)} ~ {when(d.previous_end)} 미만</small>
      <p>로그 {d.current.events.toLocaleString()}건 · 검토 기록 {d.reviews}건 · 이전 구간 로그 {d.previous.events.toLocaleString()}건</p>
      <div className="inc-stats">
        <button onClick={()=>open("auth_failures")}><span>인증 실패 · 이전 {d.previous.events?d.previous.failures+"건":"기록 없음"}</span>
          <b>{d.current.events?d.current.failures+"건":"기록 없음"}</b></button>
        <button onClick={()=>open("pending")}><span>검토할 사건 · 전체 기간</span><b>{d.pending.length}건</b></button>
        <button onClick={()=>open("first_seen")}><span>첫 관측 장비</span><b>{d.inventory[3]}대</b></button>
        <button onClick={()=>go("settings")}><span>수집기 {d.running?"동작":"중지"} · 오류 {d.failures}회</span>
          <b>출처 {d.sources[1]} / {d.sources[0]}</b></button>
      </div>
      {detail&&<article className="inc-drill" aria-live="polite">
        <div className="ws-line"><h3>{detail==="auth_failures"?"인증 실패 · 최근 20건":
          detail==="pending"?"미종결 사건 · 중요도순":detail==="first_seen"?"첫 관측 장비 · 최근 20대":
          "중요도 "+levels[detail]+" · 최근 경보 100건 중"}</h3><button onClick={()=>open(undefined)}>닫기</button></div>
        <div className="inc-stream">
          {detail==="auth_failures"?d.auth_failures.map(e=><p key={e.id}>{when(e.at)} · 인증 실패 · 이벤트 #{e.id}</p>):
           detail==="first_seen"?d.first_seen.map(r=><button key={r.id} onClick={()=>go("assets",r.id)}>{when(r.at)} · 장비 {r.id.slice(-7)} ↗</button>):
           detail==="pending"?d.pending.map(r=><button key={r.id} onClick={()=>go("cases",r.id)}>
             {levels[r.severity]} · {states[r.status]} · 사건 {r.id.slice(-7)} ↗</button>):
           d.timeline.filter(r=>r.severity===detail).reverse().map(r=><button key={r.id} onClick={()=>go("alerts",r.id)}>
             {when(r.last_at)} · {r.title} ↗</button>)}
        </div>
        {detail==="auth_failures"?<button onClick={()=>go("settings")}>수집 출처 확인</button>:
          detail==="first_seen"?<button onClick={()=>go("assets")}>모든 장비 보기</button>:
          detail==="pending"?<button onClick={()=>go("cases")}>모든 사건 보기</button>:
          <button onClick={()=>go("alerts")}>모든 경보 보기</button>}
      </article>}
      <div className="inc-grid"><div>
        <h3>경보 중요도 · 마지막 관측 기준</h3>
        {Object.entries(levels).map(([k,v])=>{const n=d.levels[k as keyof typeof levels];return <button key={k} className="inc-bar" onClick={()=>open(k as keyof typeof levels)}>
          {v}<meter max={Math.max(1,...Object.values(d.levels))} value={n}/><b>{n}건</b></button>;})}
        <small>유형별 검토 우선순위 · 누락과 중단 경보 {d.gaps}건 · 제외 {d.current.exclusions}행</small>
      </div><div><h3>이 PC의 송수신 변화</h3>
        {!d.current.minutes?<p>{period.nature==="synthetic"?"합성 로그에는 실제 송수신량을 합산하지 않습니다.":"측정 자료 없음 · 앱을 켜고 주 연결에서 분 단위 누적을 기다리세요."}</p>:
          <><table><thead><tr><th>기간</th><th>표본</th><th>수신</th><th>송신</th></tr></thead><tbody>
            {[d.previous,d.current].map((t,i)=><tr key={i}><th>{i?"선택":"이전"}</th><td>{t.minutes}분</td><td>{bytes(t.rx)}</td><td>{bytes(t.tx)}</td></tr>)}
          </tbody></table><small>분당 송신 변화 {d.delta===null?"표본 부족":d.delta.toLocaleString()+" B"}</small></>}
          <button onClick={()=>go("traffic")}>트래픽 열기 ↗</button>
      </div></div>
      {!d.current.events&&<p>선택한 기간에 로그가 없습니다. Monitoring Settings에서 읽을 폴더를 등록하거나 자료 종류를 바꾸세요.</p>}
      <div className="inc-grid"><section><h3>사건 타임라인</h3>
        <div className="inc-stream">{[...d.cases].reverse().map(r=><button key={r.id} onClick={()=>go("cases",r.id)}>
          {when(r.last_at)} · {r.id.slice(-7)} · {states[r.status]} ↗</button>)}
          {!d.cases.length&&<p>기간 내 사건이 없습니다.</p>}
        </div>
        <button onClick={()=>go("cases")}>사건 관리 →</button>
      </section><section><h3>최근 AI 분석 · 전체 자료</h3>
        <div className="inc-stream">{d.saved.map(r=><button key={r.id} disabled={fetching} onClick={()=>void showSaved(r.id)}>
          {when(Date.parse(r.created_at)/1000)} · {r.method==="openai"?"OpenAI":"오프라인"} · {r.status==="done"?"완료":"보류"} · 조회 {r.reads??0}개 ↗</button>)}
          {!d.saved.length&&<p>AI Assistant에서 결과를 저장하면 표시됩니다.</p>}</div>
        {savedError&&<p role="alert">{savedError}</p>}
        {saved&&<article className="inc-stream"><button onClick={()=>select(undefined)}>닫기</button>
          <h3>저장 결과 · {saved.id.slice(0,6)}</h3><Answer job={saved}/></article>}
      </section></div>
      <details><summary>시간순 근거 · 로그 {d.current.events}건 중 최근 20건, 경보 최대 100건</summary>
        <div className="inc-stream">{orderedTimeline(d.logs,d.timeline).map(l=>typeof l.id==="number"?
          <p key={l.id}>{when(l.at)} · {l.label} · #{l.id}</p>:
          <button key={l.id} onClick={()=>go("alerts",String(l.id))}>{when(l.at)} · {l.label} ↗</button>)}</div>
      </details>
      <div className="ws-line"><button className="ws-primary" onClick={()=>ask(range,"선택한 기간의 주요 변화와 확인할 항목을 자세히 알려줘.")}>이 기간을 AI로 분석 →</button>
        <ExportBar period={range}/></div>
    </>}
  </section>;
}
