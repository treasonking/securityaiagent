import { useState } from "react";
import { net, usePoll, type Health, type Nature, type Source } from "./data";
import { bytes, count, when } from "./net.js";
import { Notice, Tag } from "./Network";

type Data = {
  items: Source[]; kinds: Record<string, string>; settings: Record<string, number>; health: Health;
  limits: Record<string, { default: number; min: number; max: number }>;
  excluded: { source_id: string; file: string; line: number | null; position: number; reason: string; at: number }[];
};
type Folder = { folder: string; files: { name: string; size: number; modified: number; selected: boolean }[]; total: number };
const labels: Record<string, [string, string]> = {
  retention_days: ["이벤트 보존", "일"], traffic_days: ["트래픽 집계 보존", "일"], max_events: ["이벤트 최대 보관", "건"],
  unseen_hours: ["장시간 미관측 기준", "시간"], cooldown_minutes: ["같은 경보 묶음 시간", "분"], auth_failures: ["인증 실패 횟수", "회"],
  auth_window_seconds: ["인증 실패 관측 구간", "초"], denied_ports: ["거절된 서로 다른 포트", "개"], denied_window_seconds: ["포트 거절 관측 구간", "초"],
  denied_minimum: ["방화벽 거절 최소 건수", "건"], spike_multiplier: ["증가 배수", "배"], spike_minimum_mb: ["관측 로그 최소 증가량", "MB"], local_spike_minimum_mb: ["이 PC 최소 증가량", "MB"],
};
const groups = { "보존": ["retention_days", "traffic_days", "max_events"], "경보 기준": Object.keys(labels).slice(3) };
const states = { running: "수집 중", paused: "일시정지", stopped: "종료" };
const reason = (cause: unknown) => cause instanceof Error && !(cause instanceof TypeError) ? cause.message : "로컬 서버에 연결할 수 없습니다.";

function AddSource({ kinds, added }: { kinds: Record<string, string>; added: () => void }) {
  const [folder, setFolder] = useState("");
  const [found, setFound] = useState<Folder>();
  const [pattern, setPattern] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("");
  const [nature, setNature] = useState<Nature | "">("");
  const [begin, setBegin] = useState(true);
  const [silent, setSilent] = useState("60");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  async function look(value = pattern) {
    setBusy(true); setProblem("");
    try { setFound(await net<Folder>("/folder", { folder: folder.trim(), pattern: value.trim() || null })); }
    catch (cause) { setProblem(reason(cause)); setFound(undefined); }
    finally { setBusy(false); }
  }
  async function add() {
    if (!found) return;
    setBusy(true); setProblem("");
    try {
      await net("/sources", { name: name.trim(), folder: found.folder, pattern: pattern.trim(), kind, nature, from_start: begin, silent_minutes: Number(silent), start: true });
      setFound(undefined); setName(""); setPattern(""); setKind(""); added();
    } catch (cause) { setProblem(reason(cause)); }
    finally { setBusy(false); }
  }
  const matched = found?.files.filter(f => f.selected).length ?? 0;
  return <section className="ws-card ws-stack" aria-label="로그 폴더 등록"><h2>로그 폴더 등록</h2>
    <p>직접 지정한 로컬 폴더에서 선택한 파일만 읽습니다. 원본 로그와 운영체제 설정은 바꾸지 않습니다.</p>
    <form className="net-filter" onSubmit={e => { e.preventDefault(); void look(); }}><label className="grow">폴더 경로<input value={folder} required maxLength={400} placeholder="예: D:\Logs\zeek" onChange={e => { setFolder(e.target.value); setFound(undefined); }}/></label>
      <button disabled={busy || !folder.trim()}>폴더 확인</button></form>
    {found && <><p>파일 {count(found.total)}개{found.total > found.files.length && ` 중 ${found.files.length}개 표시`} · 수집할 파일을 선택하거나 이름 패턴을 입력하세요.</p>
      <div className="net-list net-files">{found.files.map(f => <button key={f.name} aria-pressed={f.selected} onClick={() => { setPattern(f.name); if (!name) setName(f.name.slice(0, 80)); void look(f.name); }}>
        <b>{f.name}</b><small>{bytes(f.size)} · 수정 {when(f.modified)}</small></button>)}{!found.files.length && <p>이 폴더에는 파일이 없습니다.</p>}</div>
      <div className="ws-fields"><label>파일 이름 또는 패턴<input value={pattern} maxLength={120} placeholder="예: conn*.log" onChange={e => setPattern(e.target.value)} onBlur={() => pattern.trim() && void look()}/></label>
        <label>출처 이름<input value={name} maxLength={80} onChange={e => setName(e.target.value)}/></label>
        <label>로그 종류<select value={kind} onChange={e => setKind(e.target.value)}><option value="" disabled>선택하세요</option>{Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>자료 구분<select value={nature} onChange={e => setNature(e.target.value as Nature)}><option value="" disabled>선택하세요</option><option value="actual">실제 자료</option><option value="synthetic">합성 자료 · 연습용</option></select></label>
        <label>시작 위치<select value={begin ? "all" : "new"} onChange={e => setBegin(e.target.value === "all")}><option value="all">기존 내용부터</option><option value="new">지금부터 추가되는 내용만</option></select></label>
        <label>새 기록이 없으면 알림 (분)<input type="number" min={1} max={43200} value={silent} onChange={e => setSilent(e.target.value)}/></label></div>
      <div className="net-actions"><button className="ws-primary" disabled={busy || !matched || !name.trim() || !kind || !nature} onClick={() => void add()}>{matched ? `파일 ${matched}개 수집 시작` : "수집할 파일을 선택하세요"}</button></div></>}
    {problem && <p className="log-alert" role="alert">{problem}</p>}</section>;
}

function SourceCard({ source, kinds, changed }: { source: Source; kinds: Record<string, string>; changed: () => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [confirm, setConfirm] = useState(false);
  async function act(path: string, body: unknown) {
    setBusy(true); setProblem("");
    try { await net(`/sources/${source.id}/${path}`, body); changed(); }
    catch (cause) { setProblem(reason(cause)); }
    finally { setBusy(false); }
  }
  const total = source.events + source.excluded;
  return <article className="net-source"><div className="ws-line"><h3>{source.name}</h3><span><Tag nature={source.nature}/> <span className={"net-tag " + (source.state === "running" ? "state-reviewed" : "")}>{states[source.state]}</span></span></div>
    <p>{kinds[source.kind] ?? source.kind} · <code>{source.folder}\{source.pattern}</code></p>
    {source.error && <p className="log-alert" role="alert">{source.error}</p>}
    {source.silent && !source.error && <p className="log-reason">{source.silent_minutes}분 동안 새 기록이 없습니다. 로그가 계속 기록되는지 확인하세요.</p>}
    <dl><dt>저장한 이벤트</dt><dd>{count(source.events)}건</dd><dt>제외 / 중복</dt><dd>{count(source.excluded)} / {count(source.duplicates)}행{total > 0 && ` · 제외율 ${(source.excluded / total * 100).toFixed(1)}%`}</dd>
      <dt>마지막 새 기록</dt><dd>{when(source.last_data_at)}</dd><dt>마지막 확인</dt><dd>{when(source.last_poll_at)}</dd>
      {source.pending && source.pending.bytes > 0 && <><dt>읽을 내용</dt><dd>{bytes(source.pending.bytes)}</dd></>}
      {source.pending && source.pending.unreadable + source.pending.skipped > 0 && <><dt>읽지 못한 파일</dt><dd>{source.pending.unreadable + source.pending.skipped}개</dd></>}</dl>
    <details><summary>파일별 저장 위치 · {source.files.length}개</summary>{source.files.map((f, i) => <p key={i}><code>{f.name}</code> · {bytes(f.offset)} / {bytes(f.size)}{f.line !== null && ` · ${count(f.line)}행까지`}{f.rotated && " · 교체된 이전 파일"}</p>)}</details>
    <div className="net-actions">{source.state !== "running" && <button className="ws-primary" disabled={busy} onClick={() => void act("state", { state: "running" })}>{source.state === "paused" ? "이어서 수집" : "수집 시작"}</button>}
      {source.state === "running" && <button disabled={busy} onClick={() => void act("state", { state: "paused" })}>일시정지</button>}
      {source.state !== "stopped" && <button disabled={busy} onClick={() => void act("state", { state: "stopped" })}>종료</button>}
      {confirm ? <><button disabled={busy} onClick={() => void act("delete", {})}>등록과 수집 이벤트 삭제</button><button onClick={() => setConfirm(false)}>취소</button><small>원본 로그, 자산, 경보는 남습니다.</small></> : <button disabled={busy} onClick={() => setConfirm(true)}>등록 해제</button>}</div>
    {problem && <p className="log-alert" role="alert">{problem}</p>}</article>;
}

function Limits({ data, changed }: { data: Data; changed: () => void }) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");
  const bad = (key: string) => { const n = Number(draft[key]); return key in draft && (!draft[key].trim() || !Number.isInteger(n) || n < data.limits[key].min || n > data.limits[key].max); };
  const dirty = Object.keys(draft).filter(key => Number(draft[key]) !== data.settings[key]);
  async function save() {
    setMessage(""); setProblem("");
    try { await net("/settings", { values: Object.fromEntries(dirty.map(key => [key, Number(draft[key])])) }); setDraft({}); setMessage("저장했습니다. 다음 확인부터 적용합니다."); changed(); }
    catch (cause) { setProblem(reason(cause)); }
  }
  return <section className="ws-card ws-stack" aria-label="보존과 경보 기준">{Object.entries(groups).map(([title, keys]) => <div key={title}><h2>{title}</h2><div className="ws-fields">{keys.map(key => {
    const limit = data.limits[key];
    return <label key={key}>{labels[key][0]} ({labels[key][1]})<input type="number" min={limit.min} max={limit.max} aria-invalid={bad(key)} value={draft[key] ?? data.settings[key]} onChange={e => { setMessage(""); setDraft({ ...draft, [key]: e.target.value }); }}/>
      <small>{count(limit.min)}~{count(limit.max)} · 기본 {count(limit.default)}</small></label>;
  })}</div></div>)}
    <div className="net-actions"><button className="ws-primary" disabled={!dirty.length || Object.keys(draft).some(bad)} onClick={() => void save()}>설정 저장</button><button disabled={!Object.keys(draft).length} onClick={() => setDraft({})}>변경 취소</button></div>
    <small>보존 기간을 줄이면 앱에 저장한 오래된 이벤트가 정리됩니다. 원본 로그, 자산, 메모, 경보는 정리하지 않습니다.</small>
    {problem && <p className="log-alert" role="alert">{problem}</p>}{message && <p role="status">{message}</p>}</section>;
}

export function MonitorSettings() {
  const { data, error, reload } = usePoll<Data>("/sources");
  if (!data) return error ? <Notice error={error} reload={reload}/> : <p role="status">수집 설정을 읽고 있습니다…</p>;
  const h = data.health;
  return <><Notice error={error} reload={reload}/>
    <section className="ws-card"><h2>등록한 로그 {data.items.length}개</h2>
      {data.items.map(s => <SourceCard key={s.id} source={s} kinds={data.kinds} changed={reload}/>)}
      {!data.items.length && <p>등록한 로그가 없습니다. 아래에서 폴더를 확인하고 읽을 파일을 선택하세요.</p>}
      {data.excluded.length > 0 && <details><summary>최근 제외한 행 · {data.excluded.length}건</summary><div className="net-table"><table><thead><tr><th>파일</th><th>위치</th><th>사유</th><th>확인 시각</th></tr></thead>
        <tbody>{data.excluded.map((e, i) => <tr key={i}><td>{e.file}</td><td>{e.line ? count(e.line) + "행" : "위치 " + count(e.position)}</td><td>{e.reason}</td><td>{when(e.at)}</td></tr>)}</tbody></table></div></details>}</section>
    <AddSource kinds={data.kinds} added={reload}/>
    <Limits data={data} changed={reload}/>
    <section className="ws-card"><h2>수집기 상태</h2><dl><dt>상태</dt><dd>{h.running ? "동작 중" : "중지됨"} · {when(h.started_at)}부터</dd><dt>CPU / 메모리</dt><dd>{h.cpu_percent === null ? "측정 전" : h.cpu_percent + "%"} / {bytes(h.memory_bytes)} · 앱 서버 전체</dd>
      <dt>최근 확인 소요</dt><dd>{h.pass_ms}ms · {h.interval}초 주기{h.failures > 0 && ` · 처리 오류 ${count(h.failures)}회${h.unsaved_minutes ? `, 이 PC 트래픽 ${count(h.unsaved_minutes)}분 저장 대기` : ""}`}</dd>
      <dt>SQLite 사용량</dt><dd>{bytes(h.storage.file_bytes)} · 실제 사용 {bytes(h.storage.used_bytes)} · 재사용 가능 {bytes(h.storage.reusable_bytes)} · 이벤트 {count(h.storage.events)}건</dd></dl></section>
  </>;
}
