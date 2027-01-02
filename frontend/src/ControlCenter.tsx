import { useEffect, useState } from "react";
import { investigationRequest } from "./api";
import { useAssistant } from "./Assistant";
import { memo } from "./agent.js";
import "./agent.css";
import {caveats,deliveryLabel,interval,type Insight} from "./insights.js";

type Observation = {
  label:string; path:string; line:number; fact:string; impact:string; action:string; level:string;
};
type Review = {id:string; files:number; lines:number; findings:Observation[]; unknown:string[]};
type Check = {key:string; label:string; cases:number; previous:number; before:string; after:string; change:string};
export type Step = {name:string;source?:string;scope?:string; origin?:"model"|"required"|"local"; status:string; summary:string; count:number; ms:number;
  refs?:{area:string;label:string;id:string|null}[]};
export type Saved = {
  id:string; created_at?:string; method:string; status:string; steps:Step[];
  verified_observation?:Saved["answer"];
  answer:null|Insight&{period?:string;coverage?:string;possible?:string;recommendation?:string;format:string; text:string; rows:string[][]; limitation:string; hypothesis?:string;missing?:string[];warnings?:string[]; selected:string[]};
};
export type Controls = {review:Review|null; regression:Check[]; saved:Saved[]};
export const api = <T,>(path:string, body?:unknown) => investigationRequest<T>("/assistant/"+path,body);

export function exportMemo(job:Saved){
  const link=document.createElement("a");
  const url=URL.createObjectURL(new Blob(["\uFEFF",memo(job)],{type:"text/markdown;charset=utf-8"}));
  link.href=url;
  link.download="review-"+job.id.slice(0,10)+".md";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),5000);
}

export function Answer({job}:{job:Saved}){
  const a=job.answer??job.verified_observation;
  if(!a)return null;
  const {limit,coverage}=caveats(a);
  const external=job.method==="openai"&&job.status==="done"&&(!a.delivery||["model","partial"].includes(a.delivery));
  const cited=a.fact_catalog?.filter(f=>a.used_facts?.some(c=>c.fact_id===f.fact_id));
  return <>
    {a.delivery&&<strong className="agent-origin" data-delivery={a.delivery} role="status">{deliveryLabel(a)}</strong>}
    {!!a.rejected_claims&&<small>근거와 연결하지 못한 설명 {a.rejected_claims}개 제외</small>}
    {a.period&&<><small>적용 · {a.period}</small>
      {!!a.analysis_plan?.comparison_range.length&&<small className="v2-compare">비교 · {interval(a.analysis_plan.comparison_range)}</small>}
      {a.analysis_plan?.source==="snapshot"&&<small>기존 근거로 다시 설명</small>}{!external&&<h3>관측한 사실</h3>}</>}
    {external&&<>{!a.delivery&&<h3>모델 해석</h3>}
      {a.warnings?.map(note=><p role="note" className="agent-warning" key={note}>{note}</p>)}</>}
    {a.format==="table"?<table><tbody>{a.rows.map(([name,text],n)=>
      <tr key={n}><th>{name}</th><td>{text}</td></tr>)}</tbody></table>:<p className="agent-answer">{a.text}</p>}
    {a.hypothesis&&<details><summary>미확인 추정 열기 · 관측 근거로 사용하지 않음</summary><p>{a.hypothesis}</p></details>}
    {!!a.missing?.length&&<p>불충분한 자료 · {a.missing.join(" / ")}</p>}
    {a.possible&&<p><b>가능한 원인</b> · {a.possible}</p>}
    {limit&&<small>확인 한계 · {limit}</small>}
    {external&&coverage&&<p>자료 범위 · {coverage}</p>}
    {a.recommendation&&<p><b>권장 확인사항</b> · {a.recommendation}</p>}
    {external&&<details aria-label="인용한 관측">
      <summary>저장 자료에서 확인한 근거</summary>
      {!!a.sentences?.length&&<small>수치는 서버가 계산했습니다. 모델이 직접 쓴 설명 {a.sentences.filter(s=>s.authored).length}문장을 검증해 표시했습니다.</small>}
      {job.steps.filter(s=>a.selected.includes(s.name)).map(s=><p key={s.name}>{s.summary}</p>)}
      {!!cited?.length&&<ul>{cited.map(f=><li key={f.fact_id}>
        {({previous:"비교 구간",change:"증감",inventory:"현재 목록",case:"사건",current:"선택 구간"} as Record<string,string>)[f.observation_scope]} · {f.label} · {f.value}{!["시각","유형","날짜"].includes(f.unit)&&f.unit}
      </li>)}</ul>}
      {!a.analysis_plan&&a.selected.some(s=>s.includes("assessment")||s==="correlate_saved_observations")&&<small>합성 평가의 증명은 응답을 대조하는 표식입니다. 관측만으로 실제 피해나 정책 변경의 원인을 확인할 수 없습니다.</small>}
    </details>}
  </>;
}

function ReviewForm({current}:{current:Review|null}){
  const [report,setReport]=useState(current);
  const [files,setFiles]=useState<File[]>([]);
  const [diff,setDiff]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const {navigate}=useAssistant();
  async function check(sample=false){
    setBusy(true);setError("");
    try{
      if(!sample&&(files.length>30||files.reduce((n,f)=>n+f.size,0)>524288))throw new Error();
      const next=sample?await api<Review>("controls/sample",{}):
        await api<Review>("controls/review",{files:await Promise.all(files.map(async f=>({path:f.name,text:await f.text()}))),diff});
      setReport(next);setDiff("");setFiles([]);
    }catch{
      setError("검토를 완료하지 못했습니다. 파일 형식·크기와 diff의 대상 경로 및 줄 수를 확인하세요. 이전 결과는 유지됩니다.");
    }finally{setBusy(false);}
  }
  return <div className="ws-stack">
    <section className="ws-card">
      <div className="ws-line"><h2>보안 구현 검토</h2>
        <button disabled={busy} onClick={()=>void check(true)}>SecurityAI 자체 검토</button></div>
      <p>소유한 파일만 선택하세요. 소스는 이 서버의 메모리에서만 읽고 실행하지 않습니다. 경로와 검토 위치는 로그인 동안 유지합니다.</p>
      <div className="review-files"><label>소스 파일 · 최대 30개
        <input key={report?.id} type="file" multiple disabled={busy} accept=".py,.js,.jsx,.ts,.tsx,.json,.yml,.yaml,.example,.template,.sample"
          onChange={e=>setFiles(Array.from(e.currentTarget.files??[]))}/></label>
        <label>Git diff · 추가 줄만 검토
          <textarea rows={3} maxLength={524288} disabled={busy} value={diff} placeholder={"+++ b/settings.py\n@@ -0,0 +1 @@\n+DEBUG = True"}
            onChange={e=>setDiff(e.currentTarget.value)}/></label></div>
      <div className="ws-line"><small>Python · JS/TS · JSON · YAML · .env.example　/　요청 전체 512 KiB</small>
        <button className="ws-primary" disabled={busy||(!files.length&&!diff.trim())} onClick={()=>void check()}>
          {busy?"검토 중…":"선택 자료 검토"}</button></div>
      <small>새 검토를 시작하면 이전 통합 대화를 비웁니다. 필요한 결과는 먼저 저장하세요.</small>
      {error&&<p role="alert">{error}</p>}
    </section>
    {report&&<section className="ws-card">
      <div className="ws-line"><h2>검토 위치 {report.findings.length}곳 · {report.files}개 파일 / {report.lines}줄</h2>
        <button onClick={()=>navigate("chat")}>AI Assistant에서 검토 →</button></div>
      <p>추가 확인이 필요한 위치입니다. 표기만으로 보호 동작이나 영향은 확정할 수 없습니다.</p>
      {!!report.unknown.length&&<p>표기 미확인 · {report.unknown.join(" · ")}</p>}
      <div className="review-list">{report.findings.map((r,i)=><details key={report.id+i} open={i===0}>
        <summary>{r.label}　<code>{r.path} L{r.line}</code>　{r.level}</summary>
        <p>{r.fact}　·　{r.impact}</p><p><b>권고</b>　{r.action}</p>
      </details>)}</div>
    </section>}
  </div>;
}

function Regression({rows}:{rows:Check[]}){
  const {navigate}=useAssistant();
  return <div className="ws-stack">
    <section className="ws-card ws-dark">
      <h2>SecurityAI 등록 테스트　/　PR #21 → 이번 후보</h2>
      <strong>{rows.filter(r=>r.after==="PASS").length} / {rows.length} <small>그룹 통과</small></strong>
      <p>새 실패 {rows.filter(r=>r.change==="REGRESSION").length}　·　해결 {rows.filter(r=>r.change==="RESOLVED").length}　·　미확인 {rows.filter(r=>r.change==="INCONCLUSIVE").length}</p>
      <button onClick={()=>navigate("chat")}>회귀 결과 질문하기 →</button>
    </section>
    <section className="ws-card">
      <h2>변경 전후 비교</h2><p>이 버전에 동봉한 합성 회귀 검사 기록입니다. 업로드한 프로젝트를 실행하거나 검사한 결과로 해석하지 마세요.</p>
      <div className="review-table"><table><thead><tr><th>검사 항목</th><th>이전</th><th>현재</th><th>변화</th></tr></thead>
        <tbody>{rows.map(r=><tr key={r.key}><td>{r.label}</td><td>{r.before} · {r.previous}</td>
          <td data-result={r.after}>{r.after} · {r.cases}</td><td>{r.change}</td></tr>)}</tbody></table></div>
      <small>건수가 달라지거나 결과가 없는 항목은 INCONCLUSIVE로 표시합니다.</small>
    </section>
  </div>;
}

export default function ControlCenter(){
  const {area}=useAssistant();
  const [data,setData]=useState<Controls>();
  const [error,setError]=useState("");
  useEffect(()=>{let live=true;
    api<Controls>("controls").then(d=>{if(live)setData(d);}).catch(()=>{if(live)setError("검토 자료를 읽지 못했습니다. 다시 로그인하세요.");});
    return ()=>{live=false;};
  },[]);
  if(!data)return <p role="status">{error||"등록된 자료를 확인하고 있습니다…"}</p>;
  return area==="code"?<ReviewForm current={data.review}/>:<Regression rows={data.regression}/>;
}
