import { useEffect, useRef, useState } from "react";
import { Answer, api, exportMemo, type Saved, type Controls } from "./ControlCenter";
import { active, replaceJob } from "./agent.js";
import { useAssistant } from "./Assistant";
import type { Selection } from "./workspace.js";
import { restoreTab, type Tab } from "./network/net.js";

type Job = Saved & {
  timings:Record<string,number>;required:string[];question:string; error:string|null; saved:boolean; plans:string[][];
  usage:{requests:number;input_tokens:number;output_tokens:number};
};
const phase:Record<string,string>={planning:"자료 선택 중",reading:"근거 조회 중",writing:"답변 검증 중",
  failed:"실패",cancelled:"중지됨",held:"판정 보류",done:"완료"};
const issue:Record<string,string>={
  PLAN_LIMIT_OR_REPEAT:"중복 조회 또는 단계 한도를 확인해 중지했습니다.",
  DATA_ERROR:"선택한 범위의 자료를 확인할 수 없습니다.", QUESTION_TOO_LONG:"질문과 근거가 너무 깁니다. 기간 또는 질문을 줄여주세요.",
  OPENAI_TIMEOUT:"모델 응답 시간이 초과됐습니다.", OPENAI_FAILURE:"모델 서비스에 연결할 수 없습니다.",
  OPENAI_AUTH:"OpenAI 인증을 확인하세요.", OPENAI_LIMIT:"OpenAI 사용 한도에 도달했습니다.",
  DIALOGUE_CHANGED:"조회 중 근거가 변경되었습니다. 새로고침해 주세요.",
  UNVERIFIED_ANSWER:"형식·인용·수치를 확인할 수 없어 답변을 폐기했습니다.",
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
  const {mode,selecting,navigate}=useAssistant();
  const [controls,setControls]=useState<Controls>();
  const [jobs,setJobs]=useState<Job[]>([]);
  const [question,setQuestion]=useState(monitor?.question??"");
  const [busy,setBusy]=useState(false);
  const [problem,setProblem]=useState("");
  const [reload,refresh]=useState(0);
  const feed=useRef<HTMLDivElement>(null);
  const latest=jobs.at(-1);
  const pending=active(latest?.status);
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
      if(latest?.answer&&article)list.scrollTop+=article.getBoundingClientRect().top-list.getBoundingClientRect().top;
      else list.scrollTop=list.scrollHeight;
    }
  },[latest]);

  async function act(action:"start"|"cancel"|"save"|"reset"){
    if(busy||!controls||!mode||selecting||action==="start"&&problem)return;
    setBusy(true);setProblem("");
    try{
      if(action==="reset"){
        setJobs(await api<Job[]>("agent/reset",scope));
        return;
      }
      const result=action==="start"?
        await api<Job>("agent/start",{...scope,prompt:{method:mode.method,question:question.trim()}}):
        await api<Job>(jobsPath+latest!.id+"/"+action,{});
      setJobs(list=>replaceJob(list,result));
      if(action==="start")setQuestion("");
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
      <button disabled={!jobs.length||busy||pending} onClick={()=>void act("reset")}>대화 초기화</button></div>
    <div className="agent-scope"><button onClick={()=>navigate("code")}>
      {controls?.review?"검토 파일 "+controls.review.files+"개":"코드 검토 열기"} ↗</button>
      <button onClick={()=>navigate("regression")}>SecurityAI 회귀 {controls?.regression.length??"…"}그룹 ↗</button>
      {monitor?.period&&<span className="net-tag">
        {monitor.period.nature==="synthetic"?"합성 자료":"실제 자료"} · {monitor.period.period==="case"?"사건 "+monitor.period.case_id:periods[monitor.period.period]}
        {monitor.period.period==="custom"&&" "+[monitor.period.start!,monitor.period.end!].map(v=>new Date(v*1000).toLocaleString()).join(" ~ ")}
        <button onClick={()=>follow("period_observation")}>근거 열기</button><button onClick={monitor.clear}>범위 해제</button></span>}
      {monitor?.alert&&<span className="net-tag">선택한 모니터링 경보 <button onClick={()=>monitor.go("alerts",monitor.alert!)}>열기</button><button onClick={monitor.clear}>선택 해제</button></span>}
      <small>{mode?.method==="openai"?"질문당 최대 4회 외부 호출 · 원문 입력 주의":"오프라인 · 등록 자료에서 읽기 전용 조회"}</small>
    </div>
    <div className="agent-feed" ref={feed}>
      {!jobs.length&&<div className="agent-empty">{monitor?.period?<><p>선택한 자료에서 질문하기</p>
        {["관측한 사실과 한계를 쉽게 알려줘.","시간순으로 정리해줘.","표로 정리해줘.","우선순위를 알려줘."].map(q=>
          <button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>:<>{monitor&&<><p>네트워크 모니터링</p>
        {networkSuggestions.map(q=><button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>}
        <p>{monitor?"보안 평가와 코드":"어떤 자료를 함께 확인할까요?"}</p>
        {suggestions.map(q=><button key={q} onClick={()=>setQuestion(q)}>{q}</button>)}</>}</div>}
      {jobs.map((job,i)=><article key={job.id}>
        <p><b>{job.question}</b></p>
        <small>{job.method==="records"?"오프라인":"OpenAI"} · {phase[job.status]} · 조회 {job.steps.length}개
          {job.method==="openai"&&" · 요청 "+job.usage.requests+"회 · 입력 / 출력 토큰 "+(job.usage.input_tokens||"미집계")+" / "+(job.usage.output_tokens||"미집계")}</small>
        <div className="lab-times">{Object.entries(job.timings).map(([key,ms])=>
          <small key={key}>{({planning:"계획",reading:"조회",writing:"작성"} as Record<string,string>)[key]} {ms} ms</small>)}</div>
        {job.required.length>0&&<small>필수 자료 · {job.required.join(" / ")}</small>}
        {job.plans.map((names,n)=><div className="agent-plan" key={n}>
          <b>{n?"추가 조회":"조회 계획"}</b> {names.join(" → ")}</div>)}
        {job.error&&<p role="alert">{issue[job.error]||"분석을 완료하지 못했습니다."} ({job.error}) 모드와 설정을 확인한 뒤 다시 전송하세요.
          <button type="button" onClick={()=>setQuestion(job.question)}>질문 다시 입력</button></p>}
        <Answer job={job}/>
        {job.steps.length>0&&<details open={pending&&i===jobs.length-1}>
          <summary>도구 호출 기록과 근거 · {job.steps.length}개</summary>
          {job.steps.map(s=><div key={s.name} className="agent-step">
            <div className="ws-line"><button onClick={()=>follow(s.name)}>{s.name} ↗</button>
              <small>{s.origin==="required"?"서버 필수 대조 · ":s.origin==="model"?"모델 선택 · ":s.origin==="local"?"오프라인 선택 · ":""}{job.answer?.selected.includes(s.name)?"인용 · ":""}{phase[s.status]} · {s.count}건 · {s.ms} ms</small></div>
            <small>{s.source} · {s.scope}</small><p>{s.summary}</p>
            {monitor&&!!s.refs?.length&&<div className="agent-refs"><small>화면에서 근거 열기</small>{s.refs.map((r,n)=>
              <button key={n} onClick={()=>monitor.go(restoreTab(r.area),r.id??undefined)}>{r.label} ↗</button>)}</div>}
          </div>)}
        </details>}
      </article>)}
    </div>
    {problem&&<p role="alert">{problem} <button onClick={()=>refresh(n=>n+1)}>상태 다시 조회</button></p>}
    <form onSubmit={e=>{e.preventDefault();if(!pending&&question.trim())void act("start");}}>
      <div className="agent-composer"><input aria-label="조사 질문" value={question} maxLength={500}
        placeholder="선택한 근거에 대해 질문하세요" onChange={e=>setQuestion(e.target.value)}/>
        {pending?<button type="button" disabled={busy} onClick={()=>void act("cancel")}>작업 중지</button>:
          <button className="ws-primary" type="submit" disabled={!controls||!question.trim()||busy||!mode||selecting||!!problem}>분석 시작</button>}
      </div>
      {latest?.answer&&<div className="agent-scope">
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
