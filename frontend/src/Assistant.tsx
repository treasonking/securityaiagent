import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { investigationRequest } from "./api";

export type Area = "code" | "regression" | "overview" | "settings" | "export" | "reports" | "logs" | "incident" | "chat";
export const areas: Record<Area, string> = {
  overview: "Overview", chat: "AI Assistant", reports: "Security Assessments",
  code: "Code Review", regression: "Security Regression", logs: "Network Analysis",
  incident: "Investigations", export: "Reports", settings: "Settings",
};
export type Method = "records" | "openai";
type Mode = { method: Method; model: string | null; configured:string[]; available:string[]; can_check:boolean; checked:boolean };
const preference="securitylab.preferred-model";
function savedName(){
  try{return localStorage.getItem(preference)??""}catch{return ""}
}
type Settings = {
  setResponding:(active:boolean)=>void;
  preferred:string; prefer:(name:string)=>void;
  selectModel:(name:string)=>void; discover:()=>void; mode?: Mode; selecting: boolean; area: Area; navigate: (a: Area) => void; reload: () => void;
};
const Assistant = createContext<Settings | null>(null);
export const useAssistant = () => useContext(Assistant)!;

export function ModelBar({ area, navigate, children, responding, setResponding }: {
  responding:boolean; setResponding:Settings["setResponding"];
  area: Area; navigate: (next: Area) => void; children: ReactNode;
}) {
  const [mode, setMode] = useState<Mode>();
  const [uncertain, setUncertain]=useState(false);
  const [selecting, setSelecting] = useState(false);
  const [error, setError] = useState("");
  const [preferred,remember]=useState(savedName);
  function prefer(name:string){
    if(name&&(!mode?.available.includes(name)||mode.method!=="records"))return;
    try{
      if(name)localStorage.setItem(preference,name);
      else localStorage.removeItem(preference);
      remember(name);
      if(name)void load("records",name);
    }catch{setError("브라우저의 모델 기본값을 저장할 수 없습니다.")}
  }
  const pending = useRef(0);
  async function load(method?: Method, model?:string, check=false) {
    const request = ++pending.current;
    setSelecting(true);
    try {
      let next = await investigationRequest<Mode>(check?"/assistant/models/check":"/assistant/mode", check?{}:method ? { method, model } : undefined);
      if (request !== pending.current) return;
      // Only reapply a public label after explicit server-side catalog discovery.
      // Loading a preference can never turn on external transmission.
      if(check&&next.method==="records"&&next.available.includes(preferred)&&next.model!==preferred){
        next=await investigationRequest<Mode>("/assistant/mode",{method:"records",model:preferred});
        if(request!==pending.current)return;
      }
      setMode(next);
      setUncertain(false);
      setError("");
    } catch {
      if (request !== pending.current) return;
      if(!check)setUncertain(true);
      setError(check?"계정의 모델 목록을 확인하지 못했습니다. 기존 선택을 유지합니다.":"대화 설정을 확인하지 못했습니다. 전송이 중지됐습니다.");
    } finally { if (request === pending.current) setSelecting(false); }
  }
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    if (responding || selecting) return;
    const sync = () => { void load(); };
    window.addEventListener("focus", sync);
    return () => window.removeEventListener("focus", sync);
  }, [responding, selecting]);
  const external = mode?.method === "openai";
  return <Assistant.Provider value={{preferred, prefer, setResponding, mode:uncertain?undefined:mode, selecting, area, navigate, selectModel:name=>void load("openai",name), discover:()=>void load(undefined,undefined,true), reload: () => void load()}}>
    <div className={"ai-bar" + (external ? " external" : "")}>
      <div className="ai-choice" role="group" aria-label="조사 대화 모델">
        <button disabled={!mode || selecting || responding} aria-pressed={mode?.method === "records"}
          onClick={() => void load("records")}>오프라인</button>
        {mode?.model && <button disabled={selecting || responding} aria-pressed={external}
          onClick={() => void load("openai")}>OpenAI · {mode.model}</button>}
      </div>
      {error ? <span role="alert">{error} <button onClick={() => void load()}>다시 조회</button></span> :
        <span role="status">{!mode ? "대화 설정 확인 중…" : external
          ? "외부 전송 켜짐 · 로그아웃 또는 전환까지 질문마다 비용 발생 가능"
          : "외부 전송 꺼짐 · 저장된 관측으로 설명"}</span>}
    </div>
    {children}
  </Assistant.Provider>;
}

export type Evaluation = {
  run: string; label: string; state: string; verdict: string; detail: string; reason_code?: string;
  evidence: {id: string; operation: string; status: number; cross: boolean}[];
};

export function ReportPicker({ runs, choose }: {runs: string[]; choose: (ids: string[]) => void}) {
  const [reports, setReports] = useState<Evaluation[]>();
  const [error, setError] = useState(false);
  useEffect(() => {
    let mounted = true;
    investigationRequest<Evaluation[]>("/assistant/evaluations").then(rows => {
      if (mounted) setReports(rows);
    }).catch(() => { if (mounted) setError(true); });
    return () => { mounted = false; };
  }, []);
  if (error) return <p role="alert">평가 이력을 읽지 못했습니다. 새로고침하세요.</p>;
  if (!reports) return <p role="status">저장 증거를 재판정하고 있습니다…</p>;
  if (!reports.length) return <p>조회할 수 있는 저장 평가가 없습니다.</p>;
  const options = reports.map(r => <option key={r.run} value={r.run} disabled={r.state === "unavailable"}>
    {r.label} · {r.run.slice(-6)} · {r.state === "consistent" ? r.verdict : "검증 보류"}</option>);
  return <div className="log-pane ai-select">
    <label>평가 A<select value={runs[0] || ""} onChange={e => choose(e.target.value ? [e.target.value] : [])}>
      <option value="">저장된 평가 선택</option>{options}</select></label>
    <label>비교할 평가 B<select disabled={!runs.length} value={runs[1] || ""}
      onChange={e => choose(e.target.value ? [runs[0], e.target.value] : [runs[0]])}>
      <option value="">선택 안 함</option>{options.filter(o => o.key !== runs[0])}</select></label>
    <small>저장된 접근통제 평가 {reports.length}건 · 읽기 전용 · 선택한 순서대로 비교합니다.</small>
  </div>;
}

export function EvaluationDetail({ items }: {items: Evaluation[]}) {
  return <div className="ai-results">{items.map((r, i) => <article className="log-pane" key={r.run}>
    <small>평가 {"AB"[i]} · {r.label}</small>
    <h3>{r.state === "consistent" ? r.verdict : "판정 보류 · 증거 불일치"}</h3>
    <p>{r.detail}</p>
    <small>{r.reason_code}</small>
    <details><summary>근거 {r.evidence.length}건 열기</summary><code>{r.run}</code>
      {r.evidence.map((e, n) => <p key={n}><strong>{e.cross ? "교차 조회" : e.operation} · HTTP {e.status}</strong>
        <br/><code>{e.id}</code></p>)}
    </details>
  </article>)}</div>;
}
