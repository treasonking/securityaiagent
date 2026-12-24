import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  authenticateSession,
  cancelRun,
  createConversation,
  getConfig,
  getEventLog,
  getEvidence,
  getRun,
  listConversations,
  listMessages,
  listRuns,
  logoutSession,
  restoreSession,
  submitMessage,
  type AppConfig,
  type Conversation,
  type Evidence,
  type Message,
  type RunState,
} from "./api";
import { refreshRunState } from "./run-refresh.js";
import OperatorWorkspace from './OperatorWorkspace';
import OfflineLogs from './OfflineLogs';

const terminal = new Set(["COMPLETED", "CANCELLED", "TIMED_OUT", "FAILED", "INTERRUPTED"]);
const streamEvents = [
  "queued", "running", "tool_started", "tool_finished", "evidence_added",
  "report_ready", "cancelled", "timed_out", "failed", "offline_verification_imported",
];

export default function App() {
  const [operatorMode,setOperatorMode] = useState(true);
  const [logs, setLogs] = useState(() => sessionStorage.getItem("offline-view") === "open");
  function showLogs(value: boolean) {
    if (value) sessionStorage.setItem("offline-view", "open");
    else sessionStorage.removeItem("offline-view");
    setLogs(value);
  }
  const [authenticated, setAuthenticated] = useState(false);
  const [accessToken, setAccessToken] = useState("");
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConversation, setActiveConversation] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [message, setMessage] = useState("취약/수정 모드의 접근 통제 시나리오를 검증해줘.");
  const [transport, setTransport] = useState<"function" | "mcp">("function");
  const [scenario, setScenario] = useState<"access-control" | "access-control-http">("access-control");
  const [provider, setProvider] = useState<"mock" | "openai">("mock");
  const [run, setRun] = useState<RunState | null>(null);
  const [events, setEvents] = useState<string[]>([]);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const messageInputRef = useRef<HTMLTextAreaElement | null>(null);
  const activeConversationRef = useRef<string | null>(null);
  const activeRunRef = useRef<string | null>(null);
  const busy = useMemo(() => Boolean(run && !terminal.has(run.status)), [run]);

  useLayoutEffect(() => {
    const input = messageInputRef.current;
    if (!input) return;
    const resizeInput = () => {
      input.style.height = "0px";
      input.style.height = `${input.scrollHeight + input.offsetHeight - input.clientHeight}px`;
    };
    resizeInput();
    window.addEventListener("resize", resizeInput);
    return () => window.removeEventListener("resize", resizeInput);
  }, [message, authenticated, operatorMode, logs]);

  function activateConversation(conversationId: string | null) {
    activeConversationRef.current = conversationId;
    activeRunRef.current = null;
    setActiveConversation(conversationId);
  }

  function activateRun(nextRun: RunState | null) {
    activeRunRef.current = nextRun?.run_id ?? null;
    setRun(nextRun);
  }

  async function loadWorkspace() {
    const nextConfig = await getConfig();
    const nextConversations = nextConfig.offline_logs?.standalone ? [] : await listConversations();
    setConfig(nextConfig);
    setConversations(nextConversations);
    activateConversation(activeConversationRef.current ?? nextConversations[0]?.conversation_id ?? null);
  }

  useEffect(() => {
    restoreSession()
      .then(async () => {
        setAuthenticated(true);
        await loadWorkspace();
      })
      .catch(() => setAuthenticated(false));
  }, []);

  useEffect(() => {
    if (!authenticated || !activeConversation) return;
    let disposed = false;
    const conversationId = activeConversation;
    activeConversationRef.current = conversationId;
    activateRun(null);
    setEvidence([]);
    setEvents([]);
    Promise.all([listMessages(conversationId), listRuns(conversationId)])
      .then(async ([nextMessages, runs]) => {
        if (disposed || activeConversationRef.current !== conversationId) return;
        setMessages(nextMessages);
        const latest = runs[0] ?? null;
        activateRun(latest);
        if (latest) {
          const [nextEvidence, log] = await Promise.all([
            getEvidence(latest.run_id), getEventLog(latest.run_id),
          ]);
          if (
            !disposed
            && activeConversationRef.current === conversationId
            && activeRunRef.current === latest.run_id
          ) {
            setEvidence(nextEvidence);
            setEvents(log.map((item) => `${item.event_id}:${item.event_type}: ${JSON.stringify(item.payload)}`));
          }
        }
      })
      .catch((cause: Error) => !disposed && setError(cause.message));
    return () => { disposed = true; };
  }, [authenticated, activeConversation]);

  useEffect(() => {
    if (!run || terminal.has(run.status)) return;
    const runId = run.run_id;
    const conversationId = activeConversation;
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events`);
    let pollTimer: number | undefined;
    let disposed = false;

    async function refreshRun() {
      await refreshRunState({
        runId,
        conversationId,
        getRun,
        getEvidence,
        listMessages,
        isCurrent: () => (
          !disposed
          && activeConversationRef.current === conversationId
          && activeRunRef.current === runId
        ),
        isTerminal: (status) => terminal.has(status),
        commitRun: (state) => setRun(state),
        commitTerminal: ({ state, evidence: nextEvidence, messages: nextMessages }) => {
          setRun(state);
          setEvidence(nextEvidence);
          setMessages(nextMessages);
          source.close();
          if (pollTimer) window.clearInterval(pollTimer);
        },
      });
    }

    for (const type of streamEvents) {
      source.addEventListener(type, (event) => {
        if (!(event instanceof MessageEvent)) return;
        if (
          disposed
          || activeConversationRef.current !== conversationId
          || activeRunRef.current !== runId
        ) return;
        const key = `${event.lastEventId || "0"}:${type}`;
        setEvents((current) => current.some((item) => item.startsWith(`${key}:`))
          ? current
          : [...current, `${key}: ${event.data}`]);
        if (["report_ready", "cancelled", "timed_out", "failed", "offline_verification_imported"].includes(type)) {
          void refreshRun().catch((cause: Error) => setError(cause.message));
        }
      });
    }
    source.onerror = () => {
      if (!pollTimer) {
        pollTimer = window.setInterval(() => {
          void refreshRun().catch((cause: Error) => setError(cause.message));
        }, 1000);
      }
    };
    return () => {
      disposed = true;
      source.close();
      if (pollTimer) window.clearInterval(pollTimer);
    };
  }, [run?.run_id, run?.status, activeConversation]);

  async function login() {
    try {
      setError("");
      await authenticateSession(accessToken);
      setAccessToken("");
      setAuthenticated(true);
      await loadWorkspace();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "인증하지 못했습니다.");
    }
  }

  async function logout() {
    await logoutSession();
    sessionStorage.removeItem("offline-cursor");
    showLogs(false);
    setConfig(null);
    setAuthenticated(false);
    setConversations([]);
    activateConversation(null);
    activateRun(null);
  }

  async function newConversation() {
    const created = await createConversation();
    const next = await listConversations();
    setConversations(next);
    activateConversation(created.conversation_id);
  }

  async function startRun() {
    try {
      setError("");
      let conversationId = activeConversation;
      if (!conversationId) {
        const created = await createConversation();
        conversationId = created.conversation_id;
        activateConversation(conversationId);
        setConversations(await listConversations());
      }
      const submitted = await submitMessage(conversationId, message, transport, provider, scenario);
      const [state, nextMessages] = await Promise.all([
        getRun(submitted.run_id), listMessages(conversationId),
      ]);
      if (activeConversationRef.current !== conversationId) return;
      setEvents(["0:queued: submitted"]);
      setEvidence([]);
      activateRun(state);
      setMessages(nextMessages);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "작업을 시작하지 못했습니다.");
    }
  }

  async function stopRun() {
    if (!run) return;
    const runId = run.run_id;
    const conversationId = activeConversation;
    await cancelRun(runId);
    const state = await getRun(runId);
    if (
      activeConversationRef.current === conversationId
      && activeRunRef.current === runId
    ) setRun(state);
  }

  async function refreshCurrentRun() {
    if (!run) return;
    const runId = run.run_id;
    const conversationId = activeConversation;
    const [state, nextEvidence, log] = await Promise.all([
      getRun(runId), getEvidence(runId), getEventLog(runId),
    ]);
    if (
      activeConversationRef.current !== conversationId
      || activeRunRef.current !== runId
    ) return;
    setRun(state);
    setEvidence(nextEvidence);
    setEvents(log.map((item) => `${item.event_id}:${item.event_type}: ${JSON.stringify(item.payload)}`));
  }

  if (!authenticated) {
    return (
      <main className="login-shell">
        <section className="login-card">
          <p className="eyebrow">LOCAL ACCESS CONTROL</p>
          <h1>SecurityLab AI</h1>
          <p>서버에 설정한 초기 접근 토큰으로 인증하세요. OpenAI 키와 worker 토큰은 브라우저에 입력하지 않습니다.</p>
          {error && <p className="error" role="alert">{error}</p>}
          <input
            type="password"
            value={accessToken}
            onChange={(event) => setAccessToken(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && void login()}
            aria-label="초기 접근 토큰"
          />
          <button disabled={!accessToken} onClick={login}>인증</button>
        </section>
      </main>
    );
  }

  if (!config) return <main className="login-shell"><section className="login-card">
    {error || "화면을 준비하고 있습니다."}
    {error && <button onClick={() => location.reload()}>새로고침</button>}
  </section></main>;
  if (config.offline_logs && (logs || config.offline_logs.standalone)) {
    return <OfflineLogs config={config.offline_logs} onExit={() => showLogs(false)}
      onLogout={() => void logout()}/>;
  }
  if (operatorMode) return <OperatorWorkspace onChat={()=>setOperatorMode(false)}
    onLogs={()=>showLogs(true)} onLogout={()=>void logout()}/>;

  return (
    <main className="shell">
      <aside className="sidebar">
        <div>
          <p className="eyebrow">LOCAL EVIDENCE LAB</p>
          <h1>SecurityLab AI</h1>
          <p className="subtle">고정 시나리오 검증기 + LLM 후보 생성기</p>
        </div>
        <button className="new-button" onClick={newConversation}>+ 새 대화</button>
        <button className="new-button" onClick={()=>setOperatorMode(true)}>검사 워크스페이스</button>
        <button className="new-button" onClick={()=>showLogs(true)}>오프라인 로그 분석</button>
        <nav aria-label="대화 이력">
          {conversations.map((conversation) => (
            <button
              className={conversation.conversation_id === activeConversation ? "history active" : "history"}
              key={conversation.conversation_id}
              onClick={() => activateConversation(conversation.conversation_id)}
            >
              <strong>{conversation.title}</strong>
              <span>{new Date(conversation.created_at).toLocaleString()}</span>
            </button>
          ))}
        </nav>
        <button className="new-button" onClick={logout}>로그아웃</button>
        <div className="phase-note">2단계 예정: Nmap · Playwright</div>
      </aside>

      <section className="workspace">
        <header className="topbar">
          <button onClick={()=>setOperatorMode(true)}>검사 워크스페이스</button>
          <div><span className="status-dot" /> 인증된 단일 사용자 · synthetic-only</div>
          <div className="scope">lab-web / {scenario}</div>
        </header>

        <section className="conversation" aria-live="polite">
          {messages.length === 0 && (
            <div className="empty-state">
              <p className="eyebrow">EVIDENCE BEFORE CLAIMS</p>
              <h2>접근 통제를 재현 가능한 증거로 확인하세요.</h2>
              <p>후보 판단과 verifier 확정 결과를 분리하고, 원문 HTML·쿠키·토큰은 표시하지 않습니다.</p>
            </div>
          )}
          {messages.map((item) => (
            <article className={`message ${item.role}`} key={item.message_id}>
              <span>{item.role === "user" ? "사용자" : "SecurityLab"}</span>
              <p>{item.content}</p>
            </article>
          ))}

          {run && (
            <section className="run-card">
              <div className="run-heading">
                <div><p className="eyebrow">RUN STATUS</p><h2>{run.report?.verdict ?? run.status}</h2></div>
                <div className="run-actions">
                  {!busy && <button className="refresh" onClick={refreshCurrentRun}>결과 새로고침</button>}
                  {busy && <button className="danger" onClick={stopRun}>실행 중단</button>}
                </div>
              </div>
              {run.report && (
                <>
                  <div className="result-grid">
                    <div><span>Target mode</span><strong>{run.report.mode}</strong></div>
                    <div><span>Provider</span><strong>{run.report.provider_mode}</strong></div>
                    <div><span>Transport</span><strong>{run.report.tool_transport}</strong></div>
                  </div>
                  <p className="subtle">{run.report.scope_policy
                    ? `정책: ${run.report.scope_policy.profile_id} r${run.report.scope_policy.revision} · HTTP ${run.report.scope_policy.effective_limits.max_requests}회 / 도구 ${run.report.scope_policy.effective_limits.max_tool_calls}회 · 응답 ${run.report.scope_policy.effective_limits.max_response_bytes}B · 요청 ${run.report.scope_policy.effective_limits.timeout_seconds}초 / 실행 ${run.report.scope_policy.effective_limits.run_timeout_seconds}초 · 초당 ${run.report.scope_policy.effective_limits.requests_per_second}회 / 동시 ${run.report.scope_policy.effective_limits.max_concurrency}개`
                    : "정책: legacy / 미기록"}</p>
                  <p className="subtle">{run.report.verification_basis === "http_observation" ? "판정 기준: HTTP 관측 · 서버 로그 미사용 · 테스트한 계정과 리소스에 한정" : `Target log: ${run.report.environment.target_server_log}`}</p>
                  <div className="decision-split">
                    <section><span>모델 후보 · 미확정</span>{run.report.finding_candidates.length === 0 ? <p>모델 후보 없음 · 접근 통제 판정은 별도 증거 기반입니다.</p> : run.report.finding_candidates.map((item) => <p key={item.finding_type}>{item.finding_type}: {item.rationale}</p>)}</section>
                    <section><span>Verifier · 증거 확정</span>{run.report.verified_findings.map((item) => <p key={item.finding_type}>{item.verdict}: {item.reason}</p>)}</section>
                  </div>
                </>
              )}
              <details><summary>정제된 기술 이벤트 ({events.length})</summary><ol className="event-list">{events.map((item) => <li key={item}>{item}</li>)}</ol></details>
              <details>
                <summary>정제된 증거 ({evidence.length})</summary>
                <div className="evidence-list">{evidence.map((item) => <article key={item.evidence_id}><strong>{item.purpose}</strong><code>{item.method} {item.path} → {item.status_code}</code><span>{item.synthetic_document_marker ?? "marker 없음"} · {item.server_observation}</span></article>)}</div>
              </details>
              {run.report?.recommendations.map((item) => <p className="recommendation" key={item}>{item}</p>)}
              {run.report?.warnings.map((item) => <p className="warning" key={item}>{item}</p>)}
            </section>
          )}
        </section>

        <footer className="composer">
          {error && <p className="error" role="alert">{error}</p>}
          <div className="controls">
            <label>대상<select disabled><option>lab-web</option></select></label>
            <label>시나리오<select value={scenario} onChange={(event) => setScenario(event.target.value as "access-control" | "access-control-http")}><option value="access-control">access-control · 로그 대조</option><option value="access-control-http">access-control-http · HTTP 관측</option></select></label>
            <label>Provider<select value={provider} onChange={(event) => setProvider(event.target.value as "mock" | "openai")}><option value="mock">mock · 검증됨</option><option value="openai" disabled={!config?.providers.openai.configured}>OpenAI · {config?.providers.openai.configured ? "설정됨/미검증" : "미설정"}</option></select></label>
            <label>도구 연결<select value={transport} onChange={(event) => setTransport(event.target.value as "function" | "mcp")}><option value="function">function / worker API</option><option value="mcp">SDK-managed MCP</option></select></label>
          </div>
          <div className="input-row"><textarea ref={messageInputRef} aria-label="검증 요청" value={message} onChange={(event) => setMessage(event.target.value)} rows={1} /><button disabled={busy || !message.trim()} onClick={startRun}>검증 실행</button></div>
          <small>자유문은 실행 계획을 바꾸지 않습니다. 등록된 고정 시나리오와 도구 순서만 실행합니다.</small>
        </footer>
      </section>
    </main>
  );
}
