import { useEffect, useRef, useState } from "react";
import { logRequest, type AppConfig } from "./api";
import { areas, type Area, ModelBar, useAssistant } from "./Assistant";
import Investigation from "./FindingInvestigation";
import { citedPosition, sameFinding, type Citation, type Scope } from "./investigation.js";
import { firstFinding, logNotice, restoreLog, selection, type Cursor, type Section } from "./log-selection.js";
import "./offline-logs.css";
import Workspace from "./AssessmentHub";
import ControlCenter from "./ControlCenter";
import { restoreRuns } from "./workspace.js";
import { Dashboard, type AskPeriod } from "./network/IncidentDesk";
import type { Period } from "./network/period.js";
import Network, { useNetworkTab } from "./network/Network";
import { restoreTab } from "./network/net.js";

type Analysis = {
  analysis_id: string; created_at: string; source: "normal" | "exercise" | "upload" | "linked" | "lab";
  status: "completed" | "invalid";
  summary: { accepted: number; excluded: number; alerts: number; deferred: number; total_lines: number };
  errors: { line: number; reason: string }[];
};
type Finding = {
  number: number; rule_id: string; title: string; subject: string; start: string; end: string;
  current_start?: string; current_end?: string; values: string; limits: string; reason: string; evidence_count: number;
};
type Listing = Analysis & { findings: Finding[]; page_size: number };
type Evidence = Finding & Scope & { event_ids: string[]; page: number; page_size: number };
const sources = { lab:"실습 가져오기", linked:"연관 분석 실습", exercise: "혼합 샘플", normal: "정상 샘플", upload: "업로드 파일" };
const sections = { alerts: "경보", deferred: "판정 보류" };
const time = (value: string) => value.replace("T", " ").replace(".000000Z", "Z");
const date = (value: string) => new Date(value).toLocaleString("ko-KR", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

function useRead<T>(path: string, revision = 0) {
  const [attempt, retry] = useState(0);
  const [response, setResponse] = useState<{ key: string; value?: T; error?: string }>();
  const key = [path, revision, attempt].join("|");
  useEffect(() => {
    let current = true;
    logRequest<T>(path).then(value => {
      if (current) setResponse({ key, value });
    }).catch(() => {
      if (current) setResponse({ key, error: "조회하지 못했습니다. 다시 조회하거나 이력에서 선택하세요." });
    });
    return () => { current = false; };
  }, [path, key]);
  const active = response?.key === key ? response : null;
  return {
    data: active?.value,
    fallback: active?.error ? <div role="alert">{active.error} <button onClick={() => retry(attempt + 1)}>다시 조회</button></div>
      : <p role="status">불러오는 중…</p>,
  };
}

function Pages({ name, page, more, go }: { name: string; page: number; more: boolean; go: (page: number) => void }) {
  if (page === 1 && !more) return null;
  return <nav className="log-pages" aria-label={name}>
    <button disabled={page === 1} onClick={() => go(page - 1)}>이전</button>
    <span>{page}쪽</span><button disabled={!more} onClick={() => go(page + 1)}>다음</button>
  </nav>;
}

type ReviewProps = { cursor: Cursor; choose: (c: Cursor) => void; };

function FindingReview({ cursor, choose }: ReviewProps) {
  const {area} = useAssistant();
  const [ref, setRef] = useState<Citation | null>(null);
  const [revision, reload] = useState(0);
  function cite(next: Citation | null) {
    setRef(next);
    if (next && sameFinding(cursor, next)) {
      choose({ ...cursor, evidencePage: next.page });
      reload(n => n + 1);
    }
  }
  const detail = <article className="log-pane log-detail" aria-label="판정 상세">
      <Details cursor={cursor} choose={next => { setRef(null); choose(next); }}
        citation={ref} revision={revision}/>
    </article>;
  return <div className="log-stack">
    {area === "chat" ? <details className="ai-context" open={!!ref}>
      <summary>선택한 항목의 관측·근거 열기</summary>{detail}
    </details> : detail}
    <Investigation key={cursor.evidencePage} cursor={cursor} cite={cite}/>
  </div>;
}

function Details({ cursor, choose, citation, revision }: ReviewProps & {
  citation: Citation | null; revision: number;
}) {
  const { id, section, number, evidencePage } = cursor;
  const { data: item, fallback } = useRead<Evidence>(`/${id}/${section}/${number}?page=${evidencePage}`, revision);
  const selected = item && citedPosition(cursor, item, citation);
  const target = useRef<HTMLLIElement>(null);
  const group = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (selected && target.current && group.current) {
      group.current.open = true;
      target.current.focus({ preventScroll: true });
      target.current.scrollIntoView({ block: "center" });
    }
  }, [selected, item, citation]);
  if (!item) return fallback;
  const offset = (item.page - 1) * item.page_size;
  return <>
    <div className="log-line"><span className={"log-badge " + section}>{sections[section]} {number}</span>
      <code>{item.rule_id}</code>
      <button className="inv-jump" onClick={() => document.getElementById("inv-input")?.focus()}>
        {section === "alerts" ? "이 경보 조사" : "이 보류 조사"} ↓
      </button></div>
    <h3>{item.title}</h3>
    <p className="log-reason">{item.reason}</p>
    <dl>
      <dt>대상</dt><dd>{item.subject}</dd>
      <dt>관측 시간</dt><dd>{time(item.start)} ~ {time(item.end)}</dd>
      {item.current_start && item.current_end && <><dt>현재 구간</dt><dd>{time(item.current_start)} ~ {time(item.current_end)}</dd></>}
      <dt>관측값</dt><dd>{item.values}</dd>
      <dt>적용 기준</dt><dd>{item.limits}</dd>
    </dl>
    <details open className="log-ids" ref={group}>
      <summary>근거 이벤트 ID · 총 {item.evidence_count.toLocaleString()}개</summary>
      {citation && !selected && <p role="alert">인용과 일치하는 근거를 찾지 못했습니다.</p>}
      <ol start={offset + 1}>{item.event_ids.map((value, i) => <li key={i}
        aria-current={selected === i + 1 ? "true" : undefined} tabIndex={-1}
        ref={selected === i + 1 ? target : null}><code>{value}</code></li>)}</ol>
      {selected && <div className="log-line"><strong role="status">인용 근거 {offset + selected}번 · {citation?.event_id}</strong>
        <button onClick={() => document.getElementById("inv-reply")?.focus()}>답변으로 돌아가기</button></div>}
      <Pages name="근거 페이지" page={item.page} more={offset + item.event_ids.length < item.evidence_count}
        go={evidencePage => choose({ ...cursor, evidencePage })}/>
    </details>
  </>;
}

function Result({ cursor, choose }: ReviewProps) {
  const { area, navigate } = useAssistant();
  const { id, section, page, number } = cursor;
  const { data: row, fallback } = useRead<Listing>(`/${id}?section=${section}&page=${page}`);
  if (!row) return fallback;
  const s = row.summary;
  const notice = logNotice(row);
  const current = row.findings.find(item => item.number === number);
  return <>
    <div className="log-line log-context">
      <strong>{sources[row.source]} · {date(row.created_at)}</strong><code>{id}</code>
    </div>
    {area === "logs" && <div className="log-stats">
      {([["처리 행", s.accepted], ["제외 행", s.excluded], ["경보", s.alerts], ["판정 보류", s.deferred]] as const)
        .map(([label, count]) => <div key={label}><span>{label}</span><strong>{count.toLocaleString()}</strong></div>)}
    </div>}
    {notice && <p className={row.status === "invalid" ? "log-alert" : "log-reason"} role="status">{notice}</p>}
    {row.errors.length > 0 && <details className="log-errors" open={row.status === "invalid"}>
      <summary>제외 사유 · {s.excluded}건 중 {row.errors.length}건 표시</summary>
      {row.errors.map(e => <p key={e.line}>{e.line}행 · {e.reason}</p>)}
    </details>}
    {area === "incident" && current && <div className="ai-incident">
      <strong>조사 대상 · {current.subject}</strong>
      <span>{sections[section]} {number}　/　{current.title}</span>
      <button onClick={() => navigate("chat")}>이 항목으로 대화 →</button>
    </div>}
    {area !== "logs" && !row.findings.length &&
      <button onClick={() => navigate("logs")}>다른 분석 선택</button>}
    {row.status === "completed" && (s.alerts > 0 || s.deferred > 0) &&
    <div className={area === "chat" ? "log-review ai-conversation" : "log-review"}>
      <div className="log-pane">
        <nav aria-label="판정 구분" className="log-tabs">
          {(["alerts", "deferred"] as Section[]).map(k => <button key={k} aria-pressed={section === k}
            onClick={() => choose(selection(id, k))}>{sections[k]} {s[k].toLocaleString()}</button>)}
        </nav>
        <div className="log-items" key={section + page}>
          {row.findings.map(item => <button key={item.number} aria-pressed={number === item.number}
            onClick={() => choose(selection(id, section, page, item.number))}>
            <span>{String(item.number).padStart(2, "0")}</span>
            <div><strong>{item.title}</strong><small>{item.subject} · 근거 {item.evidence_count.toLocaleString()}개</small></div>
          </button>)}
          {!row.findings.length && <p>{sections[section]} 항목이 없습니다.</p>}
        </div>
        <Pages name="결과 페이지" page={page} more={page * row.page_size < s[section]}
          go={p => choose(selection(id, section, p, (p - 1) * row.page_size + 1))}/>
      </div>
      {current
        ? <FindingReview key={id + section + number} cursor={cursor} choose={choose}/>
        : <p>목록에서 결과를 선택하세요.</p>}
    </div>}
  </>;
}

type Props = { config: NonNullable<AppConfig["offline_logs"]>; onExit: () => void; onLogout: () => void };

export default function OfflineLogs({ config, onExit, onLogout }: Props) {
  const [cursor, setCursor] = useState(() => restoreLog(sessionStorage.getItem("offline-cursor")));
  const [page, setPage] = useState(1);
  const [revision, refresh] = useState(0);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [responding, setResponding] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const history = useRead<{ items: Analysis[]; has_more: boolean }>(`?page=${page}`, revision);
  const [area, setArea] = useState<Area>(()=>{const last=sessionStorage.getItem("ws-area");return last&&Object.hasOwn(areas,last)?last as Area:"overview";});
  const [runs, setRuns] = useState<string[]>(()=>restoreRuns(sessionStorage.getItem("ws-runs")));
  const [range,setRange]=useState(()=>["start","end"].map(k=>sessionStorage.getItem("ws-"+k)||""));
  useEffect(()=>{["start","end"].forEach((k,i)=>sessionStorage.setItem("ws-"+k,range[i]));},[range]);
  useEffect(()=>{sessionStorage.setItem("ws-runs",JSON.stringify(runs));},[runs]);
  const [source, setSource] = useState<"integrated" | "findings">(()=>sessionStorage.getItem("ws-source")==="findings"?"findings":"integrated");
  useEffect(()=>{sessionStorage.setItem("ws-source",source);},[source]);
  const evaluation = ["overview","reports","export","settings"].includes(area) || (area === "chat" && source === "integrated");
  const monitored = !!config.network;
  const network = useNetworkTab(restoreTab(sessionStorage.getItem("net-tab")));
  // Keep the dashboard selection while following an evidence link or asking a follow-up.
  const [period,setPeriod]=useState<Period>({period:"today",nature:"actual"});
  const [dates,setDates]=useState(["",""]);
  const [picked, pick] = useState<{ alert: string | null; question: string; period?:Period }>({ alert: null, question: "" });
  function navigate(next: Area) {
    if (next === "chat" && area !== "chat") setSource(area==="incident"||area==="logs"&&(!monitored||network.tab==="log")?"findings":"integrated");
    pick(prev => ({ ...prev, question: "" }));
    sessionStorage.setItem("ws-area",next);
    setArea(next);
    document.querySelector(".log-main")?.scrollTo(0, 0);
  }
  // Links from other screens to "logs" mean the uploaded-log analysis, not the last monitoring tab.
  function open(next: Area) {
    if (next === "logs") network.go("log");
    navigate(next);
  }
  function ask(alert: string | null, question = "") {
    navigate("chat");
    setSource("integrated");
    pick({ alert, question });
  }
  const askPeriod:AskPeriod=(period,question)=>{
    navigate("chat");
    setSource("integrated");
    pick({alert:null,period,question});
  };
  const monitor = monitored ? { ...picked, askPeriod, clear: () => pick({ alert: null, question: "" }),
    go: (...place: Parameters<typeof network.go>) => { navigate("logs"); network.go(...place); } } : undefined;
  const max = config.max_bytes / 1048576;

  function choose(next: Cursor | null) {
    setError("");
    if (next) sessionStorage.setItem("offline-cursor", JSON.stringify(next));
    else sessionStorage.removeItem("offline-cursor");
    setCursor(next);
  }

  async function submit(source: File | "normal" | "exercise" | "linked") {
    if (busy) return;
    if (typeof source !== "string" && source.size > config.max_bytes) {
      setError(`파일이 ${max} MiB를 초과했습니다. 더 작은 파일을 선택하세요.`);
      return;
    }
    setError("");
    setBusy(true);
    choose(null);
    try {
      const item = await logRequest<Analysis>(typeof source === "string" ? "/samples/" + source : "", source);
      choose(firstFinding(item));
      if(source==="linked"){
        setRange(["",""]);
        const linked="run_e573a6e9ec6d4823a48fe554e6b0790f";
        setRuns(prev=>prev[0]===linked?prev:[linked]);
        navigate("reports");
      }
      setFile(null);
      if (input.current) input.current.value = "";
    } catch (cause) {
      setError(cause instanceof Error && !(cause instanceof TypeError) ? cause.message
        : "응답을 받지 못했습니다. 다시 분석하기 전에 이력을 확인하세요.");
    } finally {
      setPage(1);
      refresh(v => v + 1);
      setBusy(false);
    }
  }

  const intake = <section className="log-import" aria-label="분석 입력">
    <div className="log-file">
      <input ref={input} type="file" accept=".jsonl" aria-label="JSONL 파일 선택" disabled={busy}
        onChange={e => { setFile(e.target.files?.[0] ?? null); setError(""); }}/>
      <button className="log-primary" disabled={!file || busy} onClick={() => file && void submit(file)}>파일 분석</button>
    </div>
    <div className="log-line">
      <small>UTF-8 JSONL · 최대 {max} MiB · 비식별 자료만 사용하세요.</small>
      <div className="log-samples"><span>샘플로 실행</span>
        <button disabled={busy} onClick={() => void submit("exercise")}>혼합 샘플</button>
        <button disabled={busy} onClick={() => void submit("normal")}>정상 샘플</button>
        <button disabled={busy} onClick={() => void submit("linked")}>연관 분석 실습</button>
      </div>
    </div>
  </section>;
  const content = <>
    {error && <p className="log-alert" role="alert">{error}</p>}
    {busy ? <p role="status">로그를 분석하고 있습니다…</p> :
      area==="code"||area==="regression" ? <ControlCenter key={area}/> : evaluation ? <Workspace key={area} cursor={cursor} runs={runs} setRuns={setRuns} range={range} setRange={setRange}
        sample={()=>void submit("linked")} choose={choose} revision={revision} monitor={monitor}/> : cursor ? <Result cursor={cursor} choose={choose}/> :
      <section className="log-empty"><span aria-hidden="true">01 — 03</span><h2>분석할 기록을 선택하세요</h2>
        <p>혼합 샘플을 실행하면 세 가지 경보와 판정 보류의 근거를 살펴볼 수 있습니다.</p>
        <div>파일 또는 샘플 선택　→　결과 확인　→　근거 ID 검토</div>
        {area !== "logs" && <button onClick={() => open("logs")}>네트워크 로그 분석 열기</button>}
      </section>}
  </>;

  return <main className="log-shell">
    <aside className="log-rail">
      <div className="log-brand"><svg width="33" height="33" viewBox="0 0 36 36" fill="none" aria-hidden="true">
        <path d="M18 2 32 8v10c0 8-7 13-14 16C11 31 4 26 4 18V8Z" stroke="currentColor" strokeWidth="2"/>
        <path d="M8 18h5l3-7 4 13 3-6h5" stroke="currentColor" strokeWidth="2" strokeLinejoin="round"/>
      </svg>SecurityLab <small>RC1</small></div>
      <nav className="ai-nav" aria-label="작업 영역">
        {(Object.keys(areas) as Area[]).map((a, i) => <button key={a} disabled={busy||responding}
          aria-current={area === a ? "page" : undefined} onClick={() => navigate(a)}>
          <span>0{i + 1}</span>{areas[a]}</button>)}
      </nav>
      <div className="log-line"><h2>분석 이력</h2>
        <button disabled={busy} onClick={() => {setPage(1);refresh(v => v + 1);}}>새로고침</button></div>
      <nav aria-label="분석 이력" className="log-history">
        {!history.data ? history.fallback : history.data.items.length === 0 ? <p>아직 저장된 분석이 없습니다.</p> :
          history.data.items.map(row => <button key={row.analysis_id} disabled={busy||responding}
            aria-pressed={cursor?.id === row.analysis_id} onClick={() => {
              if (["overview","settings","code","regression"].includes(area)) navigate("incident");
              else if (area === "logs") network.go("log");
              choose(firstFinding(row));
            }}>
            <strong>{sources[row.source]} · {row.status === "invalid" ? "입력 오류" : "경보 " + row.summary.alerts}</strong>
            <small>{date(row.created_at)} · {row.analysis_id.slice(-6)}</small>
          </button>)}
      </nav>
      <Pages name="이력 페이지" page={page} more={!!history.data?.has_more} go={setPage}/>
      <div className="log-links">
        {!config.standalone && <button disabled={busy} onClick={onExit}>이전 화면</button>}
        <button disabled={busy} onClick={onLogout}>로그아웃</button>
      </div>
    </aside>
    <section className="log-main">
      <div className="log-wrap">
        <ModelBar area={area} navigate={open} responding={responding} setResponding={setResponding}>
        <header><p className="eyebrow">SECURITYLAB　 /　 {({code:"보안 구현 검토",regression:"보안 회귀 비교",overview:"보안 현황",reports:"보안 평가 결과",logs:monitored?"네트워크 분석":"네트워크 로그 분석",incident:"침해사고 조사",chat:"AI 분석 대화",export:"평가 보고서",settings:"설정"})[area]}</p>
          <h1>{areas[area]}</h1>
          {area === "chat" && <nav className="ai-source" aria-label="대화 근거 선택">
            <button disabled={responding} aria-pressed={evaluation} onClick={() => setSource("integrated")}>통합 분석</button>
            <button disabled={responding} aria-pressed={!evaluation} onClick={() => setSource("findings")}>로그 경보·보류</button>

          </nav>}
          {area === "incident" && <p>왼쪽 이력에서 분석을 고른 뒤 경보 또는 보류를 선택해 근거와 메모를 검토하세요.</p>}
          {area==="reports" && <p>저장된 증거를 다시 판정합니다. 새 검사를 실행하지 않습니다.</p>}
          {area === "logs" && (!monitored || network.tab === "log") && <>
          <p>방화벽 흐름과 인증 기록을 분석합니다. 서버의 임시 사본은 삭제하고 분석 결과와 근거 ID를 이력에 저장합니다.</p></>}</header>
        {monitor && area==="overview" && <Dashboard go={monitor.go} ask={askPeriod} period={period} set={setPeriod} dates={dates} change={setDates}/>}
        {monitored && area === "logs" ? <Network askPeriod={askPeriod} tab={network.tab} focus={network.focus} go={network.go} ask={ask}
          log={<>{intake}{content}</>}/> : <>{area === "logs" && intake}{content}</>}
        </ModelBar>
      </div>
    </section>
  </main>;
}
