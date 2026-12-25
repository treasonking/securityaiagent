import { useEffect, useRef, useState } from "react";
import { investigationRequest } from "./api";
import { latestRequest, sameFinding, type Citation, type Scope } from "./investigation.js";
import type { Cursor } from "./log-selection.js";

type Answer = Scope & {
  page: number; question: string; method: "records" | "openai"; model_called: boolean;
  lead: string; limits: string; check: string; citations: Citation[];
  facts: {
    title: string; subject: string; start: string; end: string; values: string;
    reason: string; limits: string; evidence_count: number;
  };
};
type Preview = { answer: Answer; review?: object };
type Note = { note_id: string; saved_at: string; question: string };
type Notebook = { items: Note[]; has_more: boolean };
type Props = { cursor: Cursor; model: boolean | string; cite: (ref: Citation | null) => void };

const suggestions = ["왜 경보가 떴어?", "어떤 근거가 있어?", "이 기록으로 무엇까지 판단할 수 있어?"];
const errorText = (err: unknown) => err instanceof Error && !(err instanceof TypeError)
  ? err.message : "응답을 받지 못했습니다. 저장 여부는 메모 목록에서 확인하세요.";

function Explanation({ answer, cite }: { answer: Answer; cite: Props["cite"] }) {
  const { facts } = answer;
  return <>
    <div className="inv-question">{answer.question}</div>
    <div className="inv-answer">
      <small>{answer.model_called ? "OpenAI 초점 선택 · 모델 호출함" : "저장 기록 기반 설명 · 모델 호출 없음"}</small>
      {answer.lead === answer.limits && <h4>판단할 수 없는 점</h4>}
      <p className="inv-lead">{answer.lead}</p>
      <h4>관측한 사실</h4>
      <p>{facts.subject} · {facts.title}</p>
      <p>{facts.values}</p>
      <small>{facts.start} ~ {facts.end}</small>
      <p><strong>적용 기준</strong>　{facts.limits}</p>
      <p>{facts.reason}</p>
      {answer.lead !== answer.limits && <><h4>판단할 수 없는 점</h4><p>{answer.limits}</p></>}
      <h4>확인할 근거</h4>
      <p>{answer.check}</p>
      <div className="inv-citations" aria-label="확인된 인용">
        {answer.citations.map(ref => <button key={ref.position} type="button"
          aria-label={"근거 " + ref.event_id + " 열기"} onClick={() => cite({ ...ref })}>
          <code>{ref.event_id}</code> ↗
        </button>)}
      </div>
      <small>저장된 ID만 표시합니다. 총 {facts.evidence_count}개 중 {answer.page}쪽을 인용했습니다.</small>
    </div>
  </>;
}

export default function Investigation({ cursor, model, cite }: Props) {
  const { id, section, number, evidencePage } = cursor;
  const base = "/" + id + "/" + section + "/" + number;
  const [question, setQuestion] = useState("");
  const [external, setExternal] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState<"ask" | "model" | "save" | "read" | "">("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [notes, setNotes] = useState<Notebook>();
  const [loadError, setLoadError] = useState("");
  const [page, setPage] = useState(1);
  const [revision, refresh] = useState(0);
  const [gate] = useState(latestRequest);
  const reply = useRef<HTMLDivElement>(null);

  useEffect(() => () => gate.invalidate(), [gate]);
  useEffect(() => { setExternal(false); }, [evidencePage]);
  useEffect(() => {
    let active = true;
    setLoadError("");
    setNotes(undefined);
    investigationRequest<Notebook>(base + "/notes?page=" + page).then(data => {
      if (active) setNotes(data);
    }).catch(err => { if (active) setLoadError(errorText(err)); });
    return () => { active = false; };
  }, [base, page, revision]);

  function show(result: Preview, message = "") {
    if (!sameFinding(cursor, result.answer) ||
        result.answer.citations.some(ref => !sameFinding(cursor, ref) || ref.page !== result.answer.page)) {
      throw new Error("다른 항목의 답변입니다. 이력을 다시 확인하세요.");
    }
    setPreview(result);
    setBusy("");
    setNotice(message);
    setError("");
    cite(null);
  }
  useEffect(() => {
    if (preview) reply.current?.scrollIntoView({ block: "nearest" });
  }, [preview]);

  function fail(err: unknown) {
    setBusy("");
    setError(errorText(err));
  }
  function ask(text: string) {
    if (busy || !text.trim()) return;
    const method = model && external ? "openai" : "records";
    setExternal(false);
    setBusy(method === "openai" ? "model" : "ask");
    setNotice("");
    setError("");
    setPreview(undefined);
    cite(null);
    void gate.run(() => investigationRequest<Preview>(base + "/ask",
      { question: text.trim(), page: evidencePage, method }), result => {
        show(result);
        setQuestion("");
      }, fail);
  }
  function save() {
    if (busy || !preview?.review) return;
    setExternal(false);
    setBusy("save");
    setError("");
    void gate.run(() => investigationRequest(base + "/notes", preview.review), () => {
      show({ answer: preview.answer }, "분석 메모를 저장했습니다.");
      setPage(1);
      refresh(n => n + 1);
    }, fail);
  }
  function reopen(note: Note) {
    if (busy) return;
    setExternal(false);
    setPreview(undefined);
    cite(null);
    setBusy("read");
    setError("");
    void gate.run(() => investigationRequest<Preview>(base + "/notes/" + note.note_id),
      result => show(result, "저장한 분석 메모입니다."), fail);
  }
  return <section className="log-pane inv-panel" aria-label="저장 기록 조사">
    <div className="log-line">
      <h3>{section === "alerts" ? "이 경보 조사" : "이 보류 조사"}</h3>
      <small>{section === "alerts" ? "경보" : "판정 보류"} {number} · 근거 {evidencePage}쪽</small>
    </div>
    {typeof model === "string" && <>
      <div className="inv-method" role="group" aria-label="다음 질문의 설명 방식">
        <button type="button" aria-pressed={!external} disabled={!!busy}
          onClick={() => setExternal(false)}>오프라인 · 기본</button>
        <button type="button" aria-pressed={external} disabled={!!busy}
          onClick={() => setExternal(true)}>OpenAI · {model}</button>
      </div>
      <small>{external
        ? "다음 질문 한 번만 유료 호출합니다. 질문 유형·보류 여부·근거 수·임시 참조만 전송합니다."
        : "저장 기록으로 설명합니다. OpenAI를 선택하면 다음 한 질문의 설명 초점만 정합니다."}</small>
    </>}
    <div className="inv-prompts">
      {suggestions.map((q, i) => {
        const text = section === "deferred" && i === 0 ? "왜 판정이 보류됐어?" : q;
        return <button key={q} disabled={!!busy} onClick={() => ask(text)}>{text}</button>;
      })}
    </div>
    <form onSubmit={event => {event.preventDefault(); ask(question);}}>
      <input id="inv-input" type="text" value={question} maxLength={500} disabled={!!busy}
        aria-label="직접 질문" placeholder="선택한 기록에 대해 질문하세요" autoComplete="off"
        onChange={event => setQuestion(event.target.value)}/>
      <button className="inv-primary" disabled={!!busy || !question.trim()}>
        {external ? "OpenAI로 질문하기" : "질문하기"}</button>
    </form>
    {model === true && <label className="inv-opt"><input type="checkbox" checked={external} disabled={!!busy}
      onChange={e => setExternal(e.target.checked)}/> 다음 질문만 OpenAI로 설명 초점 선택 · 유형, 수치와 임시 참조 전송</label>}
    <small>{typeof model !== "string" && (external ? "다음 질문에만 모델 사용 · " : "기본 방식은 저장 기록 기반 설명 · ")}
      질문에 비밀정보를 넣지 마세요.</small>
    {busy && <p role="status">{busy === "model" ? "OpenAI에 설명 초점만 요청 중…" :
      busy === "save" ? "저장 중…" : "기록을 확인하고 있습니다…"}</p>}
    {error && <p role="alert" className="log-alert">{error}</p>}
    {preview && <div ref={reply} id="inv-reply" tabIndex={-1}>
      <Explanation answer={preview.answer} cite={cite}/>
      <div className="log-line inv-footer">
        {preview.review && <><small>질문과 답변, 확인된 인용을 이 항목에 저장합니다.</small>
          <button className="inv-primary" disabled={!!busy} onClick={save}>분석 메모 저장</button></>}
        {notice && <strong role="status">{notice}</strong>}
      </div>
    </div>}
    <section className="inv-notes" aria-label="저장한 분석 메모">
      <div className="log-line"><h4>저장한 분석 메모</h4>
        <button disabled={!!busy} onClick={() => refresh(n => n + 1)}>목록 갱신</button></div>
      {loadError ? <p role="alert">{loadError}</p> : !notes ? <small>메모 조회 중…</small>
        : notes.items.length === 0 ? <small>이 항목에 저장된 메모가 없습니다.</small>
        : notes.items.map(note => <button key={note.note_id} className="inv-note" disabled={!!busy}
            onClick={() => reopen(note)}>
            <span>{note.question}</span><small>{new Date(note.saved_at).toLocaleString("ko-KR")} · 열기</small>
          </button>)}
      {(page > 1 || notes?.has_more) && <nav aria-label="메모 페이지" className="log-pages">
        <button disabled={page === 1} onClick={() => setPage(page - 1)}>이전</button>
        <span>{page}쪽</span>
        <button disabled={!notes?.has_more} onClick={() => setPage(page + 1)}>다음</button>
      </nav>}
    </section>
  </section>;
}
