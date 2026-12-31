import { useEffect, useState } from "react";
import { investigationRequest, writeHeaders } from "./api";
import { type Evaluation, useAssistant } from "./Assistant";
import LabImport from "./LabImport";
import ModelStudy from "./ModelStudy";
import QualityReview from "./QualityReview";
import AgentPanel, { type Monitor } from "./AgentPanel";
import { filtered, selectionKey, type Selection } from "./workspace.js";
import { selection, type Cursor } from "./log-selection.js";
import "./workspace.css";

type Row = Evaluation & {
  control?:string;
  target:string; scenario:string; started:string; finished:string; provider:string; transport:string;
  policy:string|null; revision:number|null; snapshot:string|null; criteria:string; count:number;
  http:number|null; tools:number|null; original:string; comparable:string[];
};
type History = {analysis_id:string; created_at:string; source:string; summary:{alerts:number;deferred:number}};
type Overview = {total:number;vulnerable:number;blocked:number;held:number;verified:number;
  alerts:number;analyses:number;runs:Row[];recent:History[]};
type View = {
  items:Row[]; comparison:null|{status:string;reason:string;limit:string};
  observation:{status:string;telemetry:string;events:number;in_window:number;devices:number;alerts:number[];coverage:string;
    excluded:number;conflicts:number;start?:string;end?:string;
    matches:{ref:string;kind:string;via:string;delta_ms:number;device?:string;evidence?:string}[]};
  preview?:{digest:string;sections:[string,string[]][]};
  alert?:{title:string;number:number;event_ids:string[];evidence_count:number};
  notes:{note_id:string;saved_at:string}[];
};
type Props = {cursor:Cursor|null;runs:string[];setRuns:(ids:string[])=>void;
  range:string[];setRange:(v:string[])=>void;choose:(c:Cursor|null)=>void;
  sample:()=>void;revision:number;monitor?:Monitor};
const btnLabels:Record<string,string>={VULNERABLE:"취약",BLOCKED_BY_ACCESS_CONTROL:"차단",INCONCLUSIVE:"보류"};
const names:Record<string,string>={lab:"실습 가져오기",linked:"연관 분석 실습",exercise:"혼합 샘플",normal:"정상 샘플",upload:"업로드한 로그"};
const stamp=(s:string)=>s ? s.slice(0,16).replace("T"," ") : "시각 미상";
const display=(i:Row)=>i.label.replace("합성 · ","").replace("-normal","");
const tail=(v:string)=>v.slice(-7);

function useData<T>(path:string, revision:number, selection?:Selection) {
  const key = JSON.stringify([path,revision,selection]);
  const [result,setResult]=useState<{key:string;data?:T;error?:string}>();
  useEffect(()=>{
    let active=true;
    void investigationRequest<T>("/assistant/"+path,selection).then(data=>{
      if(active) setResult({key,data});
    }).catch(e=>{if(active)setResult({key,error:e instanceof Error?e.message:"자료 조회 실패"});});
    return ()=>{active=false;};
  },[key]);
  return result?.key===key?result:undefined;
}

function Badge({row}:{row:Row}) {
  return <span className={"ws-badge "+row.verdict}>{row.state==="unavailable"?"검증 불가":
    row.state==="withheld"?"불일치":btnLabels[row.verdict]}</span>;
}

function Home({data,open,openAnalysis}:{data:Overview;open:(id:string)=>void;openAnalysis:(c:Cursor)=>void}) {
  const {navigate}=useAssistant();
  const pct=(n:number)=>data.total?100*n/data.total:0;
  const chart=data.total ? `conic-gradient(#b94832 ${pct(data.vulnerable)}%, #188161 0 ${pct(data.vulnerable+data.blocked)}%, #dca744 0)`:"#dce7e0";
  return <div className="ws-home">
    <section className="ws-card ws-split">
      <div className="ws-ring" style={{background:chart}}><div><b>{data.total}</b>전체 평가</div></div>
      <div className="ws-legend"><h2>접근통제 평가</h2>
        {["취약 판정","접근통제 차단","판정 보류"].map((v,i)=><div key={v}><span>{v}</span>
          <b>{[data.vulnerable,data.blocked,data.held][i]}건</b></div>)}</div>
    </section>
    <section className="ws-card ws-dark"><h2>방어 로그</h2>
      <strong>{data.alerts.toLocaleString()}<small>건의 경보</small></strong>
      <p>저장된 분석 {data.analyses}건 기준</p>
      <button onClick={()=>navigate("logs")}>네트워크 분석 열기 →</button>
    </section>
    <section className="ws-card ws-full ws-line">
      <div><h2>증거 검증 상태</h2><p>{data.total?`최초 판정과 재판정 일치 ${data.verified}건 · 불일치 또는 검증 불가 ${data.total-data.verified}건`:"검증할 저장 평가가 없습니다."}</p>
        <small>보류 판정끼리 일치한 경우도 포함합니다. 원본의 무결성을 보증하지 않습니다.</small></div>
      <button onClick={()=>navigate("reports")}>평가 이력 보기 →</button>
    </section>
    <section className="ws-card"><h2>최근 평가 결과 <small>UTC</small></h2>
      {data.runs.slice(0,5).map(r=><button className="ws-row" key={r.run} disabled={r.state==="unavailable"} onClick={()=>open(r.run)}>
        <span>{display(r)}<small>{stamp(r.started)} · {tail(r.run)}</small></span><Badge row={r}/></button>)}
      {!data.total && <p>저장된 평가가 없습니다.</p>}
    </section>
    <section className="ws-card"><h2>최근 분석 이력 <small>UTC</small></h2>
      {data.recent.slice(0,5).map(r=><button key={r.analysis_id} className="ws-row"
        onClick={()=>openAnalysis(selection(r.analysis_id,!r.summary.alerts&&r.summary.deferred?"deferred":"alerts"))}>
        <span>{names[r.source]}<small>{stamp(r.created_at)} · {tail(r.analysis_id)}</small></span>
        <b>경보 {r.summary.alerts}건</b></button>)}
      {!data.recent.length && <p>아직 분석 이력이 없습니다. Network Analysis에서 샘플을 열 수 있습니다.</p>}
    </section>
  </div>;
}

const columns={target:"대상",scenario:"시나리오",date:"날짜 (UTC)",verdict:"판정",transport:"연결",provider:"모델"};
function Catalogue({rows,pick,selected}:{rows:Row[];pick:(v:string)=>void;selected?:string}) {
  const [filters,setFilters]=useState<Record<string,string>>({});
  const matches=filtered(rows,filters);
  return <section className="ws-card ws-catalogue">
    <div className="ws-line"><h2>저장된 평가 {matches.length}건</h2>
      <button onClick={()=>setFilters({})}>필터 초기화</button></div>
    <div className="ws-fields">{Object.entries(columns).map(([field,name])=><label key={field}>{name}
      <select value={filters[field]||""} onChange={e=>setFilters({...filters,[field]:e.target.value})}>
        <option value="">전체</option>{[...new Set(rows.map(row=>field==="date"?row.started?.slice(0,10):row[field as keyof typeof columns & keyof Row]))]
          .filter(Boolean).sort().map(value=><option key={value}>{value}</option>)}
      </select></label>)}</div>
    <div className="ws-list">{matches.map(i=><button disabled={i.state==="unavailable"} className="ws-row" aria-pressed={selected===i.run}
      key={i.run} onClick={()=>pick(i.run)}>
      <span>{display(i)}<small>{i.target} · {i.scenario} · {tail(i.run)}</small></span>
      <span>{stamp(i.started)}<small>{i.transport} / {i.provider}</small></span><Badge row={i}/></button>)}
    {!matches.length && <p>조건에 해당하는 평가가 없습니다.</p>}</div>
  </section>;
}

function Evidence({row,index}:{row:Row;index:number}) {
  return <article className="ws-card ws-details">
    <div className="ws-line"><h2>평가 {index?"B":"A"} · {tail(row.run)}</h2><Badge row={row}/></div>
    <small>{display(row)} · {stamp(row.started)} UTC</small>
    <h3>{row.verdict}</h3><small>{row.control} · {row.target} / {row.scenario}</small><p>{row.detail}</p><code>{row.reason_code}</code>
    <p>근거 {row.count}건 · HTTP {row.http??"미기록"}회 · 도구 {row.tools??"미기록"}회</p>
    <details><summary>적용 정책과 재판정 내역</summary>
      <p>최초 {row.original} · 재판정 {row.state==="consistent"?"일치":"보류"}</p>
      <p>{row.target} / {row.scenario} / {row.provider} / {row.transport}</p>
      <p>{row.criteria} · {row.policy??"정책 미기록"} · rev {row.revision??"—"}</p><code>{row.snapshot}</code>
    </details>
    <details><summary>근거 {row.count}건 열기</summary>
      <div className="ws-scroll"><code>{row.run}</code>{row.evidence.map((e,j)=><p key={j}>
        <b>{j+1} · {e.cross?"교차 조회":e.operation} · HTTP {e.status}</b><br/><code>{e.id}</code>
      </p>)}</div>
    </details>
  </article>;
}

function Download({preview,selection}:{preview:NonNullable<View["preview"]>;selection:Selection}){
  const [approved,approve]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,warn]=useState("");
  async function download(format:string) {
    setBusy(true);warn("");
    try{
      const r=await fetch("/api/offline-logs/assistant/download",{method:"POST",credentials:"same-origin",
        headers:writeHeaders(),body:JSON.stringify({selection,format,digest:preview.digest,confirmed:approved})});
      if(!r.ok)throw new Error(r.status===409?"자료가 변경됐습니다. 재판정 후 다시 확인하세요.":r.status===503?"서버의 한글 글꼴을 확인하세요.":"인증 또는 다운로드가 실패했습니다.");
      const url=URL.createObjectURL(await r.blob());
      const a=document.createElement("a");a.href=url;a.download="assessment-"+preview.digest.slice(0,12)+"."+format;
      a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
    }catch(e){warn(e instanceof Error?e.message:"다운로드 실패");approve(false);}
    finally{setBusy(false);}
  }
  return <section className="ws-card">
    <div className="ws-line"><h2>보안 평가 보고서 미리보기</h2><code>{preview.digest.slice(0,12)}</code></div>
    <article className="ws-preview">{preview.sections.map(([head,rows],i)=><section key={head}>
      <h3>{i+1}. {head}</h3>{rows.map((r,n)=><p key={n}>{r}</p>)}</section>)}</article>
    <div className="ws-line"><label><input type="checkbox" checked={approved} onChange={e=>approve(e.target.checked)}/> 범위와 근거를 검토했습니다.</label>
      <div>{["md","html","pdf"].map(f=><button key={f} disabled={!approved||busy} onClick={()=>void download(f)}>
        {f==="md"?"Markdown":f.toUpperCase()} 다운로드</button>)}</div></div>
    {error&&<p role="alert">{error}</p>}
  </section>;
}

function Defense({obs,sel,range,setRange,jump}:{obs:View["observation"];sel:Selection;range:string[];
  setRange:(v:string[])=>void;jump:(n:number)=>void}){
  const [dates,edit]=useState(range);
  const [error,setError]=useState(false);
  return <section className="ws-card"><div className="ws-line"><h2>방어 로그 관측 · 평가 A</h2>
    <code>{obs.status}</code></div>
    <form className="ws-range" onSubmit={e=>{
      e.preventDefault();
      if(!dates[0]||!dates[1]||dates[0]>dates[1]){setError(true);return;}
      setRange(dates);setError(false);
    }}>
    {["시작","종료"].map((label,i)=><label key={label}>{label} UTC
      <input type="datetime-local" step={1} value={dates[i]} onChange={e=>edit(dates.map((t,n)=>n===i?e.target.value:t))}/></label>)}
    <button>시간 범위 적용</button>
    <button type="button" onClick={()=>{edit(["",""]);setRange(["",""]);setError(false);}}>기본 범위</button>
    </form>
    {error&&<p role="alert">시작과 종료 순서를 확인하세요.</p>}
    <small>{obs.start?obs.start+" ~ "+obs.end:"기본 범위는 실행 전후 1분입니다."}</small>
    {sel.analysis&&obs.start&&<p>구간 {obs.in_window}건 · 식별자 일치 {obs.events}건 · 장비 {obs.devices}대 · 연관 경보 {obs.alerts.length}건
      · 참조 불일치 {obs.conflicts}건 · 제외 {obs.excluded}행</p>}
    <b>{obs.telemetry}</b><p>{obs.coverage}</p>
    {obs.alerts.slice(0,20).map(n=><button key={n} onClick={()=>jump(n)}>경보 {n} 근거로 이동 →</button>)}
    {!!obs.matches.length&&<details><summary>연관 근거 열기 · 최대 20건</summary><div className="ws-scroll">
      {obs.matches.map(m=><p key={m.ref}><b>{m.kind} · {m.via} · 시작 대비 {m.delta_ms}ms</b><br/>
        관측 {m.ref} · 장비 {m.device||"미기록"}{m.evidence&&" · 증거 "+m.evidence.slice(0,12)}</p>)}</div></details>}
    <small>장비와 시각만으로 동일 사건을 확정하지 않습니다. 연관 분석 실습은 별도로 만든 합성 로그입니다.</small>
  </section>;
}

function Settings(){
  const {mode}=useAssistant();
  return <div className="ws-home"><section className="ws-card"><h2>모델 및 전송</h2>
    <p>사용 중 · {mode?.method==="openai"?mode.model:"오프라인"}</p>
    <p>서버 설정 · {mode?.model||(mode?.can_check?"계정 목록 확인 전":"오프라인 전용")}</p>
    <ModelStudy/><p>상단에서 전환합니다. 같은 로그인에서 질문할 때마다 선택한 모델을 사용합니다. 로그아웃하면 초기화됩니다.</p>
    <small>외부에는 정제한 질문, 임시 참조, 관측 수치, 판정과 최근 대화를 보냅니다. 질문에 민감정보를 적지 마세요.</small>
    </section><section className="ws-card"><h2>이력과 보고서</h2>
      <p>저장된 평가는 읽기 전용입니다. 시간 표시는 UTC 기준입니다.</p>
      <p>대화는 항목별 최근 8쌍을 유지합니다. 필요한 답변은 경보 화면에서 분석 메모로 저장하세요.</p>
      <p>내보내기 전 Reports에서 정제된 보고서를 검토하세요.</p></section>
    <section className="ws-card quality-panel"><QualityReview/></section></div>;
}

export default function Workspace(props:Props){
  const {area,navigate}=useAssistant();
  const [refresh,change]=useState(0);
  const board=useData<Overview>("overview",props.revision+refresh);
  const {runs,setRuns,range,setRange,cursor,choose}=props;
  const open=(id:string)=>{setRuns([id]);setRange(["",""]);if(area==="overview")navigate("reports");};
  const scope=selectionKey(runs,cursor,range.map(v=>v?v+"Z":""),props.monitor?.alert);
  const data=useData<View>("review",refresh,scope);
  const state=board?.data;
  const view=data?.data;
  if(area==="chat"&&props.monitor?.period){
    const period=props.monitor.period;
    return <AgentPanel key={JSON.stringify(period)} selection={{workspace:true,period,runs:[],analysis:null,number:1,start:null,end:null}}
      jump={()=>{}} monitor={props.monitor}/>;
  }
  if(area==="settings")return <Settings/>;
  if(!state)return <p role="status">{board?.error||"저장 증거 재판정 중…"}</p>;
  if(area==="overview")return <Home data={state} open={open} openAnalysis={c=>{choose(c);navigate("incident");}}/>;
  const first=state.runs.find(r=>r.run===runs[0]);
  const order=state.runs.filter(r=>r.run!==runs[0]&&r.state!=="unavailable");
  const comparable=(r:Row)=>first?.comparable?.includes(r.run);
  const candidates=order.filter(comparable);
  const selectRow=(id:string)=>{if(id)open(id);else setRuns([]);};
  function jump(n:number){
    if(!cursor)return;
    choose(selection(cursor.id,"alerts",Math.floor((n-1)/20)+1,n));navigate("incident");
  }
  const controls=<div className="ws-pickers">
    <label>평가 A<select value={runs[0]||""} onChange={e=>selectRow(e.target.value)}>
      <option value="">평가 선택</option>
      {state.runs.map(i=><option value={i.run} key={i.run} disabled={i.state==="unavailable"}>{display(i)} · {tail(i.run)}</option>)}
    </select></label>
    <label>평가 B · 비교 후보 {candidates.length}건<select value={runs[1]||""} disabled={!first}
      onChange={e=>setRuns(e.target.value?[runs[0],e.target.value]:runs.slice(0,1))}>
      <option value="">선택 안 함</option>
      {[candidates,order.filter(r=>!comparable(r))].map((list,j)=><optgroup key={j} label={j?"그 외 · 비교 제한":"동일 기준의 후속 평가"}>
        {list.map(i=><option value={i.run} key={i.run}>{display(i)} · {tail(i.run)}</option>)}</optgroup>)}
    </select></label>
    <label>방어 로그<select value={cursor?.id||""} onChange={e=>choose(e.target.value?selection(e.target.value):null)}>
      <option value="">선택 안 함</option>
      {cursor&&!state.recent.some(r=>r.analysis_id===cursor.id)&&<option value={cursor.id}>선택 이력 · {tail(cursor.id)}</option>}
      {state.recent.map(i=><option key={i.analysis_id} value={i.analysis_id}>{names[i.source]} · {tail(i.analysis_id)}</option>)}
    </select></label>
  </div>;
  const actions=<div className="ws-line">
    <div><button onClick={()=>change(n=>n+1)}>저장 증거 재판정</button>
      {area!=="chat"&&<button onClick={()=>navigate("chat")}>AI에게 질문</button>}
      {area!=="export"&&<button className="ws-primary" disabled={!first} onClick={()=>navigate("export")}>보고서 만들기 →</button>}</div>
    {area==="reports"&&<button onClick={props.sample}>연관 분석 실습 열기</button>}</div>;
  return <div className="ws-stack">
    {area==="reports"&&<LabImport reload={()=>change(n=>n+1)}
      open={key=>{if(key.startsWith("log_"))choose(selection(key));else open(key);}}/>}
    {area==="reports"&&<Catalogue rows={state.runs} selected={runs[0]} pick={open}/>}
    {controls}{actions}
    {data?.error&&<p className="log-alert">{data.error}</p>}
    {!data&&<p>저장 자료를 확인하고 있습니다…</p>}
    {view&&area==="chat"&&<AgentPanel key={JSON.stringify(scope)+refresh} selection={scope} jump={()=>jump(scope.number)} monitor={props.monitor}/>}
    {view&&area==="export"&&view.preview&&<Download key={view.preview.digest} preview={view.preview} selection={scope}/>}
    {view&&!first&&area!=="chat"&&<p>평가 A를 선택하세요. 비교하려면 같은 조건의 후속 평가를 B로 선택하세요.</p>}
    {view?.comparison&&<section className="ws-compare" data-status={view.comparison.status}>
      <strong>{view.comparison.status}</strong><p>{view.comparison.reason}</p><small>{view.comparison.limit}</small></section>}
    {view&&view.items.length>0&&<div className="ws-pair">
      {view.items.map((i,n)=><Evidence key={i.run} index={n} row={i}/>)}</div>}
    {view&&area==="chat"&&view.alert&&<details className="ws-card">
      <summary>선택 경보 근거 · {view.alert.title} / 메모 {view.notes.length}건 표시</summary>
      <p>근거 {view.alert.evidence_count}건 중 첫 페이지</p>
      <code>{view.alert.event_ids.join(" / ")}</code>
      <p><button onClick={()=>jump(view.alert!.number)}>근거와 메모 열기</button></p></details>}
    {view&&first&&area!=="export"&&<div id="agent-observations"><Defense obs={view.observation} sel={scope} range={range} setRange={setRange} jump={jump}/></div>}
  </div>;
}
