import { useEffect, useRef, useState } from "react";
import { copyAnswer, interval, requestText, type Usage } from "./insights.js";
import {Statistics, modelLabel} from "./QualityReview";
import { Answer, api, exportMemo, type Saved, type Controls } from "./ControlCenter";
import { active, replaceJob } from "./agent.js";
import { useAssistant } from "./Assistant";
import type { Selection } from "./workspace.js";
import { restoreTab, type Tab } from "./network/net.js";

type Job = Saved & Usage & {
  timings:Record<string,number>;required:string[];question:string; error:string|null; saved:boolean; plans:string[][];

};
const phase:Record<string,string>={planning:"자료 선택 중",reading:"근거 조회 중",writing:"답변 검증 중",
  failed:"실패",cancelled:"중지됨",held:"판정 보류",done:"완료"};
const issue:Record<string,string>={
  PLAN_LIMIT_OR_REPEAT:"중복 조회 또는 단계 한도를 확인해 중지했습니다.",
  DATA_ERROR:"선택한 범위의 자료를 확인할 수 없습니다.", QUESTION_TOO_LONG:"질문과 근거가 너무 깁니다. 기간 또는 질문을 줄여주세요.",
  OPENAI_TIMEOUT:"모델 응답 시간이 초과됐습니다.", OPENAI_FAILURE:"모델 서비스에 연결할 수 없습니다.",
  OPENAI_AUTH:"OpenAI 인증을 확인하세요.", OPENAI_LIMIT:"OpenAI 사용 한도에 도달했습니다.",
  DIALOGUE_CHANGED:"조회 중 근거가 변경되었습니다. 새로고침해 주세요.",
  UNVERIFIED_ANSWER:"형식이나 근거를 검증하지 못해 모델 설명을 제외했습니다.",
  INVALID_ANALYSIS_PLAN:"분석 계획이 유효하지 않습니다. 질문의 기간과 지표를 구체화하세요.",
  UNVERIFIED_RESULT:"조회한 결과를 검증하지 못했습니다.",
  TIMEOUT:"시간 한도를 넘겼습니다.",
};
const suggestions=["현재 프로젝트의 보안 구현 상태를 정리해줘.","이전 평가와 현재 평가를 비교해줘.",
  "기존 보안 테스트에서 새로 실패한 항목을 정리해줘.","근거가 부족한 항목을 알려줘.","이번 모의훈련 결과를 종합적으로 평가해줘.","방어 로그에서도 해당 사건이 관측됐어?",
  "코드 검토 결과와 평가 결과를 같이 설명해줘.","개발자에게 전달할 수정 권고를 정리해줘."];
const networkSuggestions=["지금 네트워크 상태를 요약해줘.","최근 1시간 동안 무엇이 변했어?","새로 관측된 장비가 있어?",
  "평소보다 송신량이 증가한 장비가 있어?","현재 모니터링이 정상적으로 동작하고 있어?","방어 관점에서 우선 확인할 항목을 정리해줘."];
const networkTools:Record<string,Tab>={get_local_network_summary:"overview",list_managed_assets:"assets",get_asset_observations:"assets",
  get_traffic_summary:"traffic",list_monitoring_alerts:"alerts",get_monitor_health:"settings",compare_observation_periods:"traffic"};
const jobsPath="agent/jobs/";
// `alert` is chosen by the operator on the monitoring screen, never by the model.
import { periods } from "./network/period.js";
export type Monitor={period?:Selection["period"];askPeriod:import("./network/IncidentDesk").AskPeriod;alert:string|null;question:string;clear:()=>void;go:(tab:Tab,id?:string)=>void};

export default function AgentPanel({selection,jump,monitor}:{selection:Selection;jump:()=>void;monitor?:Monitor}){
  const {mode,selecting,navigate,setResponding}=useAssistant();
  const [controls,setControls]=useState<Controls>();
  const [jobs,setJobs]=useState<Job[]>([]);
  const [question,setQuestion]=useState(monitor?.question??"");
  const [style,setStyle]=useState("plain");
  const [copied,mark]=useState("");
  const [busy,setBusy]=useState(false);
  const [problem,setProblem]=useState("");
  const [reload,refresh]=useState(0);
  const feed=useRef<HTMLDivElement>(null);
  const latest=jobs.at(-1);
  const pending=active(latest?.status);
  const sending=busy||(pending&&!problem);
  useEffect(()=>{
    setResponding(sending);
    return ()=>setResponding(false);
  },[sending,setResponding]);
  const scope={selection,review:controls?.review?.id??null};
  const showError=(e:unknown)=>setProblem(e instanceof Error?e.message:"진행 상황을 조회하지 못했습니다.");
  useEffect(()=>{
    let live=true;
    void api<Controls>("controls").then(async data=>{
      const items=await api<Job[]>("agent/history",{selection,review:data.review?.id??null});
      if(live){setControls(data);setJobs(items);setProblem("");}
    }).catch(e=>{if(live)showError(e);});
    return ()=>{live=false;};
  },[reload]);
  useEffect(()=>{
    if(!latest||!pending)return;
    let live=true;
    const timer=setTimeout(()=>{
      api<Job>(jobsPath+latest.id).then(job=>{
        if(live)setJobs(list=>replaceJob(list,job));
      }).catch(e=>{if(live)showError(e);});
    },320);
    return ()=>{live=false;clearTimeout(timer);};
  },[latest,pending,reload]);
  useEffect(()=>{
    const list=feed.current;
    if(list){
      const article=list.lastElementChild;
      if((latest?.answer||latest?.verified_observation)&&article)list.scrollTop+=article.getBoundingClientRect().top-list.getBoundingClientRect().top;
      else list.scrollTop=list.scrollHeight;
    }
  },[latest]);

  async function act(action:"start"|"cancel"|"save"|"reset",
    options:{text?:string;choice?:"screen"|"question";rephrase?:string}={}){
    if(busy||!controls||!mode||selecting||action==="start"&&(pending||problem))return;
    const text=options.text??requestText(question,style);
    if(action==="start"&&(!text||text.length>500))return;
    setBusy(true);setProblem("");
    try{
      if(action==="reset"){
        setJobs(await api<Job[]>("agent/reset",scope));setStyle("plain");mark("");setQuestion("");
        return;
      }
      const result=action==="start"?
        await api<Job>("agent/start",{...scope,period_choice:options.choice??"ask",rephrase:options.rephrase,prompt:{method:mode.method,question:text}}):
        await api<Job>(jobsPath+latest!.id+"/"+action,{});
      setJobs(list=>replaceJob(list,result));
      if(action==="start"&&!options.text)setQuestion("");
      if(action==="save")setControls(await api<Controls>("controls"));
    }catch(e){showError(e);}finally{setBusy(false);}
  }

  function follow(name:string){
    if(monitor&&name==="period_observation"){
      const id=monitor.period?.case_id;
      if(id)monitor.go("cases",id);
      else navigate("overview");
    }else if(monitor&&networkTools[name])monitor.go(networkTools[name]);
    else if(name==="get_security_review_summary")navigate("code");
    else if(name==="get_regression_results")navigate("regression");
    else if(name==="generate_report_draft")navigate("export");
    else if(name==="list_network_alerts")navigate("logs");
    else if(name==="correlate_saved_observations"&&selection.runs.length)document.getElementById("agent-observations")?.scrollIntoView({block:"nearest"});
    else if(["get_investigation_notes","get_alert_detail"].includes(name)&&selection.analysis)jump();
    else navigate("reports");
  }
  return <section className="ws-card agent-panel">
    <div className="ws-line"><h2>근거 기반 조사　<small role="status">{latest?phase[latest.status]:"대기"}</small></h2>
      <button disabled={!jobs.length||busy||pending} onClick={()=>void act("reset")}>새 대화 · 초기화</button></div>
    <div className="agent-scope">{!monitor?.period&&<><button disabled={sending} onClick={()=>navigate("code")}>
      {controls?.review?"검토 파일 "+controls.review.files+"개":"코드 검토 열기"} ↗</button>
      <button disabled={sending} onClick={()=>navigate("regression")}>SecurityAI 회귀 {controls?.regression.length??"…"}그룹 ↗</button></>}
      {monitor?.period&&<span className="net-tag">
        {monitor.period.nature==="synthetic"?"합성 자료":"실제 자료"} · {monitor.period.period==="case"?"사건 "+monitor.period.case_id:periods[monitor.period.period]}
        {monitor.period.period==="custom"&&" "+[monitor.period.start!,monitor.period.end!].map(v=>new Date(v*1000).toLocaleString()).join(" ~ ")}
        <button disabled={sending} onClick={()=>follow("period_observation")}>근거 열기</button><button disabled={sending} onClick={monitor.clear}>범위 해제</button></span>}
      {monitor?.alert&&<span className="net-tag">선택한 모니터링 경보 <button disabled={sending} onClick={()=>monitor.go("alerts",monitor.alert!)}>열기</button><button disabled={sending} onClick={monitor.clear}>선택 해제</button></span>}
      <small>{mode?.method==="openai"?"OpenAI · "+mode.model+" · 최대 4회 외부 전송":"오프라인 · 등록 자료에서 읽기 전용 조회"}</small>
    </div>
    <div className="agent-feed" ref={feed}>
      {!jobs.length&&<div className="agent-empty">{monitor?.period?<><p>선택한 자료에서 질문하기</p>
        {["이 로그를 설명해줘.","시간순으로 정리해줘.","근거를 표로 보여줘.","방어 담당자가 먼저 확인할 사항을 알려줘."].map(q=>
          <button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>:<>{monitor&&<><p>네트워크 모니터링</p>
        {networkSuggestions.map(q=><button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>}
        <p>{monitor?"보안 평가와 코드":"어떤 자료를 함께 확인할까요?"}</p>
        {suggestions.map(q=><button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>}</div>}
      {jobs.map((job,i)=>{const result=job.answer??job.verified_observation;
        return <article key={job.id}>
        <p><b>{job.question}</b></p>
        <details className="agent-usage"><summary>{phase[job.status]} · {modelLabel(job)} · 호출 {job.usage.requests}회</summary>
          <Statistics job={job}/>
        </details>

        {job.error&&<p role="alert">{issue[job.error]||"분석을 완료하지 못했습니다."} ({job.error}) {job.verified_observation?"자동으로 재시도하지 않았습니다.":"모드와 설정을 확인한 뒤 다시 전송하세요."}
          <button type="button" disabled={busy||pending} onClick={()=>setQuestion(job.question)}>질문 다시 입력</button>
          <button type="button" disabled={busy||pending} onClick={()=>void act("start",{text:job.question})}>현재 모드로 재시도</button></p>}
        <Answer job={job}/>
        {result?.choices&&i===jobs.length-1&&<div className="v2-choices">{(["screen","question"] as const).map(choice=>
          <button key={choice} disabled={busy||pending} onClick={()=>void act("start",{text:job.question,choice})}>
            <b>{choice==="screen"?"화면 기간":"질문 기간"} 적용</b> {interval(result?.choices?.[choice].time_range)}
            <small>비교 · {interval(result?.choices?.[choice].comparison_range)}</small>
          </button>)}</div>}
        {!!result?.incidents?.length&&<details><summary>관련 사건 {result.incidents.length}건</summary><ol className="v2-cases">{result.incidents.map(r=>
          <li key={r.id}>{monitor?<button disabled={sending} onClick={()=>monitor.go("cases",r.id)}>{r.label} ↗</button>:r.label}</li>)}</ol></details>}
        {result&&!result.clarification_required&&<div className="agent-scope">
          <button onClick={async()=>{try{await navigator.clipboard.writeText(copyAnswer(result!));mark(job.id);}
            catch{mark("failed"+job.id);}}}>{copied===job.id?"복사됨":copied==="failed"+job.id?"복사 실패 · 다시 시도":"답변 복사"}</button>
          {(job.status==="done"||job.verified_observation)&&result.analysis_plan&&<button disabled={busy||pending||selecting}
            onClick={()=>void act("start",{text:requestText("같은 근거로 다시 설명해줘.",style),rephrase:job.id})}>같은 근거로 다시 설명</button>}
          {i===jobs.length-1&&result.analysis_plan&&!pending&&["왜 그렇게 판단했어?","방금 설명에서 어려운 용어만 풀어줘."].map(q=>
            <button key={q} disabled={busy} onClick={()=>{setQuestion(q);document.getElementById("agent-question")?.focus();}}>{q}</button>)}
        </div>}
        {job.steps.length>0&&<details>
          <summary>근거 열기 · 조회 {job.steps.length}개</summary>
          {!!result?.evidence_events?.length&&<div className="v2-events">
            <b>참고 관측 · {result.evidence_events.length}건 표시</b>
            {result.evidence_events.map((r,n)=><div key={n}>{r.at} · 기록 {r.id}</div>)}
          </div>}
        <div className="lab-times">{Object.entries(job.timings).map(([key,ms])=>
          <small key={key}>{({planning:"계획",reading:"조회",writing:"작성"} as Record<string,string>)[key]} {ms} ms</small>)}</div>
        {job.required.length>0&&<small>필수 자료 · {job.required.join(" / ")}</small>}
        {job.plans.map((names,n)=><div className="agent-plan" key={n}>
          <b>{n?"추가 조회":"조회 계획"}</b> {names.join(" → ")}</div>)}

          {job.steps.map(s=><div key={s.name} className="agent-step">
            <div className="ws-line"><button disabled={sending} onClick={()=>follow(s.name)}>{s.name} ↗</button>
              <small>{s.origin==="required"?"서버 필수 대조 · ":s.origin==="model"?"모델 선택 · ":s.origin==="local"?"오프라인 선택 · ":""}{result?.selected.includes(s.name)?"인용 · ":""}{phase[s.status]} · {s.count}건 · {s.ms} ms</small></div>
            <small>{s.source} · {s.scope}</small><p>{s.summary}</p>
            {monitor&&!!s.refs?.length&&<div className="agent-refs"><small>화면에서 근거 열기</small>{s.refs.map((r,n)=>
              <button key={n} disabled={sending} onClick={()=>monitor.go(restoreTab(r.area),r.id??undefined)}>{r.label} ↗</button>)}</div>}
          </div>)}
        </details>}
      </article>})}
    </div>
    {problem&&<p role="alert">{problem} <button onClick={()=>refresh(n=>n+1)}>상태 다시 조회</button></p>}
    <form onSubmit={e=>{e.preventDefault();if(!pending&&question.trim())void act("start");}}>
      <div className="agent-composer v2-compose">
        <select aria-label="설명 난이도" value={style} onChange={e=>setStyle(e.target.value)}>
          <option value="plain">자동</option><option value="beginner">쉽게</option><option value="expert">전문가</option><option value="detail">상세</option>
        </select>
        <input id="agent-question" aria-label="조사 질문" value={question} maxLength={500-requestText("",style).length}
        placeholder="선택한 근거에 대해 질문하세요" onChange={e=>setQuestion(e.target.value)}/>
        {pending?<button type="button" disabled={busy} onClick={()=>void act("cancel")}>작업 중지</button>:
          <button className="ws-primary" type="submit" disabled={!controls||requestText(question,style).length>500||!question.trim()||busy||!mode||selecting||!!problem}>분석 시작</button>}
      </div>
      {requestText(question,style).length>500&&<small>설명 수준을 포함해 500자 이내로 줄여주세요.</small>}
      {latest?.answer&&!latest.answer.clarification_required&&<div className="agent-scope">
        <button type="button" disabled={latest.saved||busy} onClick={()=>void act("save")}>{latest.saved?"저장됨":"결과 저장"}</button>
        <button type="button" onClick={()=>exportMemo(latest)}>개발자 보고서 생성 · MD</button>
        <small>질문과 파일 원문은 저장하지 않습니다.</small></div>}
    </form>
    {!!controls?.saved.length&&<details><summary>저장 결과 · 최근 {controls.saved.length}건</summary>
      {controls.saved.map(row=><details key={row.id}><summary>{row.created_at?.slice(0,19)} UTC · {phase[row.status]} · {row.method} · {row.id.slice(0,6)}</summary>
        <Answer job={row}/><button onClick={()=>exportMemo(row)}>개발자 보고서 생성 · MD</button>
      </details>)}</details>}
  </section>;
}
