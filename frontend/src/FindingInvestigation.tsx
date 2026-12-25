import { useEffect, useRef, useState } from "react";
import { investigationRequest } from "./api";
import { latestRequest, promptCommand, sameFinding, type Citation, type Scope } from "./investigation.js";
import { EvaluationDetail, useAssistant, type Evaluation } from "./Assistant";
import type { Cursor } from "./log-selection.js";

type Narrative = {
  format: "sentence" | "table" | "prose"; text: string; rows: [string, string][];
  limitation: string; model: string; context_pairs: number;
};
type Answer = {
  tools?: string[]; draft?:[string,string[]][]; pending?:{position:number;run:string;reason:string}[];
  question: string; method: "records" | "openai"; model_called: boolean;
  lead: string; limits: string; narrative?: Narrative;
};
type Finding = Answer & Scope & {
  page: number; check: string; citations: Citation[];
  facts: {
    title: string; subject: string; start: string; end: string; values: string;
    reason: string; limits: string; evidence_count: number;
  };
};
type Turn = { answer: Answer | Finding; review?: object };
type Dialogue = { turns: Turn[]; revision: string; evaluations: Evaluation[]; method: Answer["method"] };
type Note = { note_id: string; saved_at: string; question: string };
type Notebook = { items: Note[]; has_more: boolean };
type Cite = (ref: Citation | null) => void;
type Props = { cursor: Cursor; cite: Cite } | { runs: string[] } | { workspace: import("./workspace.js").Selection };

function check(cursor: Cursor, answer: Answer | Finding) {
  if (!("citations" in answer) || !sameFinding(cursor, answer) ||
      answer.citations.some(ref => !sameFinding(cursor, ref) || ref.page !== answer.page)) {
    throw new Error("다른 항목의 답변입니다. 이력을 다시 확인하세요.");
  }
}
const errorText = (err: unknown) => err instanceof Error && !(err instanceof TypeError)
  ? err.message : "응답을 받지 못했습니다. 다시 전송하기 전에 대화를 다시 여세요.";

function Explanation({ answer, cite, saved }: { answer: Answer | Finding; cite?: Cite; saved?: boolean }) {
  const {navigate} = useAssistant();
  const n = answer.narrative;
  const finding = "citations" in answer ? answer : null;
  return <>
    <div className="inv-question">{answer.question}</div>
    <div className="inv-answer">
      <small>{saved && "저장된 메모 · 재호출 없음 · "}
        {n ? n.model + (saved ? " · 작성 당시 이전 대화 " : " · 모델 호출함 · 이전 대화 ") + n.context_pairs + "쌍 반영" :
          answer.model_called ? "기존 OpenAI 초점 선택 기록" : "저장 기록 기반 설명 · 모델 호출 없음"}</small>
      {n ? <>
        <h4>AI 해석</h4>
        {n.format === "table" ? <table><thead><tr><th>항목</th><th>설명</th></tr></thead>
          <tbody>{n.rows.map(([name, value], i) => <tr key={i}><th>{name}</th><td>{value}</td></tr>)}</tbody>
        </table> : <p className="inv-lead">{n.text}</p>}
        <small>판단 범위 · {n.limitation}</small>
      </> : <p className="inv-lead">{answer.lead}</p>}
      {answer.tools && <details className="ws-observation"><summary>관측 근거 · {answer.tools.join(", ")}</summary>
        <p>{answer.lead}</p></details>}
      {answer.draft && <details><summary>보고서 초안 11개 절 확인</summary>
        {answer.draft.map(([name,lines])=><div key={name}><b>{name}</b>{lines.map((v,i)=><p key={i}>{v}</p>)}</div>)}
        <button onClick={()=>navigate("export")}>Reports에서 현재 자료 검토</button></details>}
      {!!answer.pending?.length && <details><summary>최근 보류 근거 보기</summary>
        {answer.pending.map(r=><p key={r.run}>{r.position}. {r.run.slice(-7)} · {r.reason}</p>)}</details>}
      {answer.lead !== answer.limits && <p className="ai-limit">{answer.limits}</p>}
      {finding && <>
        <details open={!n}><summary>저장된 관측과 기준</summary>
          <p>{finding.facts.subject} · {finding.facts.title}</p>
          <p>{finding.facts.values}</p><small>{finding.facts.start} ~ {finding.facts.end}</small>
          <p><strong>적용 기준</strong>　{finding.facts.limits}</p><p>{finding.facts.reason}</p>
          <h4>확인할 근거</h4><p>{finding.check}</p>
        </details>
        <div className="inv-citations" aria-label="확인된 인용">
          {finding.citations.map(ref => <button key={ref.position} type="button"
            aria-label={"근거 " + ref.event_id + " 열기"} onClick={() => cite?.({ ...ref })}>
            <code>{ref.event_id}</code> ↗</button>)}
        </div>
        <small>확인된 근거 · 총 {finding.facts.evidence_count}개 중 {finding.page}쪽</small>
      </>}
    </div>
  </>;
}

export default function Investigation(props: Props) {
  const cursor = "cursor" in props ? props.cursor : undefined;
  const cite = "cite" in props ? props.cite : undefined;
  const base = cursor ? "/" + cursor.id + "/" + cursor.section + "/" + cursor.number : "";
  const integrated = "workspace" in props;
  const scope = integrated ? props.workspace : "runs" in props ? { runs: props.runs } : {
    analysis_id: props.cursor.id, section: props.cursor.section, number: props.cursor.number,
    page: props.cursor.evidencePage,
  };
  const key = JSON.stringify(scope);
  const {mode, selecting, reload, navigate, area} = useAssistant();
  const external = mode?.method === "openai";
  const [dialog, setDialog] = useState<Dialogue>();
  const [question, setQuestion] = useState("");
  const [opened, setOpened] = useState<Answer | Finding>();
  const [busy, setBusy] = useState("대화 조회 중…");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [notes, setNotes] = useState<Notebook>();
  const [loadError, setLoadError] = useState("");
  const [page, setPage] = useState(1);
  const [revision, refresh] = useState(0);
  const [gate] = useState(latestRequest);
  const stream = useRef<HTMLDivElement>(null);
  const alert = useRef<HTMLDivElement>(null);
  const latest = dialog?.turns.at(-1);
  useEffect(() => {
    if (error) alert.current?.scrollIntoView({block: "center"});
  }, [error]);

  useEffect(() => {
    if (!base) return;
    let active = true;
    setLoadError("");
    investigationRequest<Notebook>(base + "/notes?page=" + page).then(data => {
      if (active) setNotes(data);
    }).catch(() => { if (active) setLoadError("메모 조회 실패 · 목록을 갱신하세요."); });
    return () => { active = false; };
  }, [base, page, revision]);

  function fail(err: unknown) {
    setBusy("");
    setError(errorText(err));
    reload();
  }
  function command(action: "read" | "reset" | "ask", text = "") {
    const ask = action === "ask";
    if (ask && (busy || selecting || !mode || !dialog || !text.trim())) return;
    setBusy(ask ? (external ? "OpenAI 응답과 근거 확인 중…" : "저장 기록 확인 중…") : "대화 조회 중…");
    setError("");
    setOpened(undefined);
    setNotice("");
    if (action !== "read") cite?.(null);
    const body = ask ? promptCommand(scope, dialog!.revision, mode!.method, text) : {scope, action};
    void gate.run(() => investigationRequest<Dialogue>("/assistant/dialogue", body), data => {
      if (cursor) data.turns.forEach(t => check(cursor, t.answer));
      setDialog(data);
      if (action !== "read") setQuestion("");
      if (ask) requestAnimationFrame(() => {
        if (stream.current) stream.current.scrollIntoView({block: "nearest"});
      });
      if (mode && data.method !== mode.method) reload();
      setBusy("");
    }, fail);
  }
  useEffect(() => {
    setDialog(undefined);
    command("read");
    return () => gate.invalidate();
  }, [key, gate]);
  useEffect(() => {
    if (stream.current) stream.current.scrollTop = stream.current.scrollHeight;
    if (opened) stream.current?.scrollIntoView({block: "center"});
  }, [dialog, opened]);

  function save() {
    if (busy || !latest?.review) return;
    setBusy("저장 중…");
    setError("");
    void gate.run(() => investigationRequest(base + "/notes", latest.review), () => {
      setNotice("분석 메모를 저장했습니다.");
      setBusy("");
      setPage(1);
      refresh(n => n + 1);
    }, fail);
  }
  function reopen(note: Note) {
    if (busy || !cursor) return;
    cite?.(null);
    setBusy("메모 확인 중…");
    setError("");
    void gate.run(() => investigationRequest<Turn>(base + "/notes/" + note.note_id), result => {
      check(cursor, result.answer);
      setOpened(result.answer);
      setNotice("");
      setBusy("");
    }, fail);
  }
  const suggestions = integrated ? ["평가 결과를 정리해줘.", "수정 전후 차이가 뭐야?", "연결된 방어 경보가 있어?", "보고서 초안을 만들어줘."] : cursor ? [cursor.section === "alerts" ? "왜 경보가 떴어?" : "왜 판정이 보류됐어?",
    "어떤 근거가 있어?", "오탐 가능성은?", "추가로 어떤 방어 로그가 필요해?"] :
    ["이전 평가의 결과를 요약해줘.", "어떤 근거 때문에 이 판정이 나왔어?", "추가 확인이 필요한 부분은?",
      ...(dialog?.evaluations.length === 2 ? ["두 평가의 판정 차이를 설명해줘."] : [])];
  const locked = !!busy || selecting || !mode || !dialog;
  return <>
    {dialog?.evaluations.length ? <EvaluationDetail items={dialog.evaluations}/> : null}
    <section className="log-pane inv-panel" aria-label="저장 기록 조사">
      <div className="log-line">
        <h3>{cursor ? (cursor.section === "alerts" ? "이 경보 조사" : "이 보류 조사") : integrated ? "통합 조사 대화" : "선택한 평가 해설"}</h3>
        <button disabled={!!busy} onClick={() => command("reset")}>대화 초기화</button>
      </div>
      <small>{cursor ? cursor.id.slice(-6) + " · " + cursor.number + "번 · 근거 " + cursor.evidencePage + "쪽" : "읽기 전용"}
        {" · "}현재 로그인에서 최근 8개 질문과 답변을 유지합니다.</small>
      {error && <div ref={alert} role="alert" className="log-alert">{error} <button disabled={!!busy}
        onClick={() => {reload();command("read");}}>대화 다시 조회</button></div>}
      <div className="ai-stream" id="inv-reply" ref={stream} tabIndex={-1} aria-live="polite">
        {dialog?.turns.map((turn, i) => <Explanation key={i} answer={turn.answer} cite={cite}/>)}
        {opened && <div className="ai-opened"><button onClick={() => setOpened(undefined)}>메모 닫기</button>
          <Explanation answer={opened} cite={cite} saved/></div>}
      </div>
      {latest?.review && !opened && !error && <div className="log-line inv-footer">
        <small>마지막 질문과 답변, 인용을 저장합니다.</small>
        <button className="inv-primary" disabled={!!busy} onClick={save}>분석 메모 저장</button>
      </div>}
      {notice && <strong role="status">{notice}</strong>}
      <div className="inv-prompts">
        {suggestions.map(text => <button key={text} disabled={locked} onClick={() => setQuestion(text)}>{text}</button>)}
        {external && ["쉽게 설명해줘", "한 문장으로 요약해줘", "표로 정리해줘"].map(text =>
          <button key={text} disabled={locked} onClick={() => setQuestion(text)}>{text}</button>)}
      </div>
      {external ? <p className="ai-disclosure">외부 전송 켜짐 · 정제한 질문, 수치와 판정, 임시 참조 및 이 항목의 최근 OpenAI 대화를 보냅니다. 민감정보를 입력하지 마세요.</p> :
        <small>오프라인에서는 저장된 자료를 요약합니다. 민감정보를 입력하지 마세요.</small>}
      <form onSubmit={event => {event.preventDefault(); command("ask", question);}}>
        <input id="inv-input" type="text" value={question} maxLength={500} disabled={!!busy}
          aria-label="직접 질문" placeholder={latest ? "이어 질문하세요" : "선택한 기록에 대해 질문하세요"}
          autoComplete="off" onChange={event => setQuestion(event.target.value)}/>
        <button className="inv-primary" disabled={locked || !question.trim()}>
          {external ? "OpenAI로 질문하기" : "질문하기"}</button>
      </form>
      {busy && <p role="status">{busy}</p>}
      {area !== "chat" && <button onClick={() => navigate("chat")}>AI 분석 대화에서 계속 →</button>}
      {base && <section className="inv-notes" aria-label="저장한 분석 메모">
        <div className="log-line"><h4>저장한 분석 메모</h4>
          <button disabled={!!busy} onClick={() => refresh(n => n + 1)}>목록 갱신</button></div>
        {loadError ? <p role="alert">{loadError}</p> : !notes ? <small>메모 조회 중…</small> :
          !notes.items.length ? <small>이 항목에 저장한 메모가 없습니다.</small> :
          notes.items.map(note => <button key={note.note_id} className="inv-note" disabled={!!busy}
            onClick={() => reopen(note)}>
            <span>{note.question}</span><small>{new Date(note.saved_at).toLocaleString("ko-KR")} · 열기</small>
          </button>)}
        {(page > 1 || notes?.has_more) && <nav className="log-pages" aria-label="메모 페이지">
          <button disabled={page === 1} onClick={() => setPage(page - 1)}>이전</button>
          <span>{page}쪽</span>
          <button disabled={!notes?.has_more} onClick={() => setPage(page + 1)}>다음</button>
        </nav>}
      </section>}
    </section>
  </>;
}
