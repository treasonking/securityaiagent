import { useEffect, useRef, useState, type FormEvent } from "react";
import { net, sourceName, usePoll, type Asset, type AssetDetail, type Nature, type NetEvent } from "./data";
import { bytes, count, fileFormat, when } from "./net.js";
import { Notice, Tag, type Go } from "./Network";
import { Topology } from "./Topology";

type Counts = { total: number; managed: number; unmanaged: number; trusted: number; never_observed: number };
type Listing = { items: Asset[]; total: number; page: number; size: number; counts: Counts };
const kinds: Record<string, string> = { ip: "IP", mac: "MAC", host: "호스트 이름", external: "자산 번호" };
const bases: Record<string, string> = { mac: "MAC 주소", "ip+host": "IP와 호스트 이름", lease: "주소 할당 기록의 IP와 MAC", external: "자산 번호", host: "호스트 이름만", ip: "IP 주소만 (잠정)", new: "신규 관측" };
const reason = (cause: unknown) => cause instanceof Error && !(cause instanceof TypeError) ? cause.message : "로컬 서버에 연결할 수 없습니다.";
export function eventText(e: NetEvent) {
  const kind = ({ flow: "흐름", auth: "인증", dhcp: "주소 할당", firewall: "방화벽", ids: "침입 탐지" } as Record<string, string>)[e.kind] ?? e.kind;
  const action = e.action && (({ allow: "허용", deny: "거절", success: "성공", failure: "실패", unanswered: "응답 없음", ids: "탐지" } as Record<string, string>)[e.action] ?? e.action);
  return [kind, action, e.dst ? `${e.src ?? "?"} → ${e.dst}${e.port ? ":" + e.port : ""}` : e.src, e.proto,
    e.sent !== null || e.returned !== null ? `송신 ${bytes(e.sent)} / 수신 ${bytes(e.returned)}` : null].filter(Boolean).join(" · ");
}

function Detail({ id, go, changed, close, moved }: { id: string; go: Go; changed: () => void; close: () => void; moved: (id: string) => void }) {
  const { data, error, reload } = usePoll<AssetDetail>("/assets/" + id, 0);
  const [draft, setDraft] = useState<{ name: string; type: string; area: string; note: string }>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState("");
  const [confirm, setConfirm] = useState<string>();
  const box = useRef<HTMLElement>(null);
  const ready = !!data;
  useEffect(() => { if (ready) box.current?.focus({ preventScroll: true }); }, [ready]);
  if (!data) return <article className="ws-card net-detail">{error ? <><Notice error={error} reload={reload}/><button onClick={close}>닫기</button></> : <p role="status">자산을 읽고 있습니다…</p>}</article>;
  const value = draft ?? { name: data.name, type: data.type ?? "", area: data.area ?? "", note: data.note };
  async function act(path: string, body: unknown, message: string) {
    setBusy(true); setProblem(""); setSaved("");
    try { const next = await net<AssetDetail>(path, body); setSaved(message); setDraft(undefined); setConfirm(undefined); changed(); if (next.id !== id) moved(next.id); else reload(); }
    catch (cause) { setProblem(reason(cause)); }
    finally { setBusy(false); }
  }
  const field = (key: "name" | "type" | "area", label: string, max: number) => <label>{label}
    <input value={value[key]} maxLength={max} onChange={e => { setSaved(""); setDraft({ ...value, [key]: e.target.value }); }}/></label>;
  return <article className="ws-card net-detail" ref={box} tabIndex={-1} aria-label="자산 상세">
    <div className="ws-line"><h2>{data.name}</h2><button onClick={close}>닫기</button></div>
    <p><span className={"net-tag " + (data.managed ? "main" : "unmanaged")}>{data.managed ? "관리 자산" : "미확인 장비"}</span>{data.trusted && <span className="net-tag state-reviewed">신뢰함</span>}</p>
    <dl><dt>현재 IP</dt><dd>{data.ip.join(", ") || "기록 없음"}</dd><dt>MAC</dt><dd>{data.mac.join(", ") || "기록 없음"}</dd>
      <dt>최초 관측</dt><dd>{when(data.first_seen)}</dd><dt>마지막 관측</dt><dd>{when(data.last_seen)}</dd>
      <dt>식별 근거</dt><dd>{bases[data.basis ?? ""] ?? data.basis ?? "사용자 입력"}</dd>
      <dt>자료 출처</dt><dd>{data.sources.map(s => <span key={s.name}>{sourceName(s.name)} <Tag nature={s.nature}/> </span>)}</dd></dl>
    <small>마지막 관측은 수집한 기록 기준입니다. 기록이 없다고 장비가 꺼진 것은 아닙니다.</small>
    <form onSubmit={e => { e.preventDefault(); void act("/assets/" + id, value, "저장했습니다."); }}>
      <div className="ws-fields">{field("name", "표시 이름", 120)}{field("type", "장비 유형", 60)}{field("area", "네트워크 그룹", 60)}</div>
      <label className="net-note">메모<textarea rows={3} maxLength={2000} value={value.note} onChange={e => { setSaved(""); setDraft({ ...value, note: e.target.value }); }}/></label>
      <div className="net-actions"><button className="ws-primary" disabled={busy || !draft}>변경 저장</button>
        <button type="button" disabled={busy} onClick={() => void act("/assets/" + id, { trusted: !data.trusted }, data.trusted ? "신뢰를 해제했습니다." : "신뢰 장비로 등록했습니다.")}>{data.trusted ? "신뢰 해제" : "신뢰 장비로 등록"}</button>
        {(!data.trusted || !data.managed) && <button type="button" disabled={busy} onClick={() => void act("/assets/" + id, { managed: !data.managed }, data.managed ? "관리 대상에서 제외했습니다." : "관리 자산으로 등록했습니다.")}>{data.managed ? "관리 대상에서 제외" : "관리 자산으로 등록"}</button>}</div></form>
    {problem && <p className="log-alert" role="alert">{problem}</p>}{saved && <p role="status">{saved}</p>}
    {data.duplicates.length > 0 && <section className="net-dupes"><h3>같은 IP를 쓰는 다른 자산</h3><p>IP가 같아도 다른 장비일 수 있습니다. 같은 장비로 확인한 경우에만 합치세요.</p>
      {data.duplicates.map(d => <div key={d.id} className="ws-line"><span>{d.name} · {d.ip}</span>{confirm === d.id ? <span>
        <button className="ws-primary" disabled={busy} onClick={() => void act(`/assets/${id}/merge`, { into: d.id }, "두 자산을 합쳤습니다.")}>합치기 확인 · 되돌릴 수 없음</button>
        <button onClick={() => setConfirm(undefined)}>취소</button></span> : <span><button onClick={() => moved(d.id)}>상세</button><button onClick={() => setConfirm(d.id)}>이 자산으로 합치기</button></span>}</div>)}</section>}
    <details><summary>식별 정보 이력 · {data.identities.length}건</summary><ul className="net-evidence">{data.identities.map((i, n) => <li key={n}><b>{kinds[i.kind] ?? i.kind}</b> {i.value}{!i.current && " (이전 값)"}
      <small>{sourceName(i.source)} · {when(i.first_seen)} ~ {when(i.last_seen)}</small></li>)}</ul></details>
    <details><summary>관련 경보 · {data.alerts.length}건</summary>{data.alerts.map(a => <button className="ws-row" key={a.id} onClick={() => go("alerts", a.id)}><span>{a.title}<small>{when(a.last_at)}</small></span>→</button>)}</details>
    <details open><summary>최근 이벤트 · {data.events.length}건</summary><ul className="net-evidence">{data.events.map(e => <li key={e.id}><b>{when(e.at)}</b> {eventText(e)}<small>{e.file}{e.line ? ` · ${e.line}행` : ""} · 이벤트 #{e.id}</small></li>)}</ul>
      {!data.events.length && <p>저장된 이벤트가 없습니다. 보존 기간이 지난 이벤트는 정리됩니다.</p>}</details>
  </article>;
}

type Preview = {
  columns: string[] | null; mapping: Record<string, string>; digest: string; fields: Record<string, string>; committed: boolean; already: boolean; problem?: string;
  result: { rows: number; assets: number; created: number; matched: number; excluded: number; changes: number; errors: { line: number; reason: string }[] } | null;
};
type Input = { name: string; format: "csv" | "json" | "winfw" | "zeek"; text: string; nature: Nature; managed: boolean };

function ImportForm({ changed, close }: { changed: () => void; close: () => void }) {
  const [input, setInput] = useState<Input>();
  const [nature, setNature] = useState<Nature | "">("");
  const [preview, setPreview] = useState<Preview>();
  const [mapping, setMapping] = useState<Record<string, string>>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const turn = useRef(0);
  function edit(next: Input) { turn.current++; setInput(next); setPreview(undefined); setMapping(undefined); setProblem(""); }
  async function choose(file?: File) {
    if (!file) return;
    if (file.size > 5 * 1048576) { setProblem("파일 크기가 5 MiB를 초과했습니다."); return; }
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      edit({ name: file.name.slice(0, 80), text, format: fileFormat(file.name), nature: "actual", managed: true });
    } catch { setProblem("UTF-8 텍스트 파일만 읽을 수 있습니다."); }
  }
  async function send(commit: boolean, map = mapping) {
    if (!input || !nature) return;
    const request = ++turn.current;
    setBusy(true); setProblem("");
    try {
      const body = { ...input, nature, ...(map ? { mapping: map } : {}), ...(commit ? { digest: preview?.digest } : {}) };
      const next = await net<Preview>("/import/" + (commit ? "commit" : "preview"), body);
      if (request !== turn.current) return;
      setPreview(next); setMapping(next.columns ? next.mapping : undefined);
      if (next.committed) changed();
    } catch (cause) { if (request === turn.current) { setProblem(reason(cause)); if (commit) setPreview(undefined); } }
    finally { setBusy(false); }
  }
  const r = preview?.result;
  return <section className="ws-card ws-stack" aria-label="자산 자료 가져오기">
    <div className="ws-line"><h2>자산 자료 가져오기</h2><button onClick={close}>닫기</button></div>
    <p>선택한 파일의 내용만 이 PC의 앱 데이터베이스에 저장합니다. 원본 파일은 바꾸지 않습니다. 직접 입력한 이름과 메모는 덮어쓰지 않습니다.</p>
    <input type="file" aria-label="자산 자료 파일" accept=".csv,.json,.jsonl,.log,.txt" disabled={busy} onChange={e => void choose(e.target.files?.[0])}/>
    {input && <div className="ws-fields">
      <label>출처 이름<input value={input.name} maxLength={80} onChange={e => edit({ ...input, name: e.target.value })}/></label>
      <label>형식<select value={input.format} onChange={e => edit({ ...input, format: e.target.value as Input["format"] })}>
        <option value="csv">CSV · DHCP 임대, 장비 목록, NMS</option><option value="json">JSON · 장비 목록, NMS</option><option value="winfw">Windows 방화벽 로그</option><option value="zeek">Zeek JSON 로그</option></select></label>
      <label>자료 구분<select value={nature} onChange={e => { setNature(e.target.value as Nature); edit(input); }}><option value="" disabled>선택하세요</option>
        <option value="actual">실제 자료</option><option value="synthetic">합성 자료 · 연습용</option></select></label>
      {(input.format === "csv" || input.format === "json") && <label>등록 방식<select value={input.managed ? "yes" : "no"} onChange={e => edit({ ...input, managed: e.target.value === "yes" })}>
        <option value="yes">관리 자산으로 등록</option><option value="no">미확인 장비로 등록</option></select></label>}</div>}
    {input && !preview && <button className="ws-primary" disabled={busy || !nature || !input.name.trim()} onClick={() => void send(false)}>{busy ? "확인 중…" : "내용 확인"}</button>}
    {problem && <p className="log-alert" role="alert">{problem}</p>}
    {preview?.columns && !preview.committed && !preview.already && mapping && <><h3>열 연결</h3><div className="ws-fields">{Object.entries(preview.fields).map(([field, name]) =>
      <label key={field}>{name}<select disabled={busy} value={mapping[field] ?? ""} onChange={e => {
        const next = { ...mapping }; if (e.target.value) next[field] = e.target.value; else delete next[field];
        setMapping(next); void send(false, next);
      }}><option value="">사용 안 함</option>{preview.columns!.map(c => <option key={c}>{c}</option>)}</select></label>)}</div></>}
    {preview?.problem && <p className="log-reason">{preview.problem}</p>}
    {preview?.already && <p role="status" className="log-reason">같은 내용과 설정으로 이미 가져온 자료입니다. 중복 저장하지 않았습니다.</p>}
    {r && <div role="status"><div className="net-figures">{([["읽은 행", r.rows], ["신규 자산", r.created], ["기존 자산과 일치", r.matched], ["식별 정보 변경", r.changes], ["제외한 행", r.excluded]] as const).map(([label, n]) =>
      <div key={label}><span>{label}</span><strong>{count(n)}</strong></div>)}</div>
      {r.errors.length > 0 && <details open><summary>제외 사유</summary>{r.errors.map((e, i) => <p key={i}>{e.line}행 · {e.reason}</p>)}</details>}</div>}
    {r && (preview!.committed ? <p role="status">가져오기를 저장했습니다.</p> : <button className="ws-primary" disabled={busy || !r.assets} onClick={() => void send(true)}>{busy ? "처리 중…" : `자산 ${count(r.assets)}대 저장`}</button>)}
  </section>;
}

function AddForm({ changed, close }: { changed: (id: string) => void; close: () => void }) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    setBusy(true); setProblem("");
    try {
      changed((await net<Asset>("/assets", { name: text("name"), ip: text("ip") || null, mac: text("mac") || null, type: text("type") || null,
        area: text("area") || null, note: text("note"), trusted: form.get("trusted") === "on" })).id);
    } catch (cause) { setProblem(reason(cause)); setBusy(false); }
  }
  return <form className="ws-card ws-stack" onSubmit={e => void submit(e)} aria-label="자산 직접 등록">
    <div className="ws-line"><h2>자산 직접 등록</h2><button type="button" onClick={close}>닫기</button></div>
    <div className="ws-fields"><label>표시 이름<input name="name" required maxLength={120}/></label><label>IP 주소<input name="ip" maxLength={60}/></label>
      <label>MAC 주소<input name="mac" maxLength={40}/></label><label>장비 유형<input name="type" maxLength={60} placeholder="PC, 프린터, 서버"/></label><label>네트워크 그룹<input name="area" maxLength={60}/></label></div>
    <label className="net-note">메모<textarea name="note" rows={2} maxLength={2000}/></label>
    <label className="net-check"><input type="checkbox" name="trusted"/>신뢰 장비로 등록</label>
    {problem && <p className="log-alert" role="alert">{problem}</p>}
    <button className="ws-primary" disabled={busy}>등록</button></form>;
}

export function Assets({ focus, go }: { focus?: string; go: Go }) {
  const [view, setView] = useState<"list" | "map">(() => !focus && sessionStorage.getItem("net-assets") === "map" ? "map" : "list");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [state, setState] = useState("all");
  const [page, setPage] = useState(1);
  const [selected, select] = useState<string | undefined>(focus);
  const [form, open] = useState<"import" | "add">();
  const { data, stale, error, reload } = usePoll<Listing>(view === "list" ? `/assets?search=${encodeURIComponent(search)}&state=${state}&page=${page}` : null);
  useEffect(() => { const t = window.setTimeout(() => { setSearch(typed.trim()); setPage(1); }, 250); return () => window.clearTimeout(t); }, [typed]);
  function show(next: "list" | "map") { sessionStorage.setItem("net-assets", next); setView(next); }
  const detail = selected && <Detail key={selected} id={selected} go={go} changed={reload} close={() => select(undefined)} moved={select}/>;
  return <>
    <div className="net-filter"><div className="net-switch" role="group" aria-label="보기"><button aria-pressed={view === "list"} onClick={() => show("list")}>목록</button><button aria-pressed={view === "map"} onClick={() => show("map")}>구성도</button></div>
      {view === "list" && <><label>검색<input type="search" value={typed} maxLength={80} placeholder="이름, IP, MAC" onChange={e => setTyped(e.target.value)}/></label>
        <label>구분<select value={state} onChange={e => { setState(e.target.value); setPage(1); }}><option value="all">전체</option><option value="managed">관리 자산</option><option value="unmanaged">미확인 장비</option><option value="trusted">신뢰 장비</option><option value="duplicates">같은 IP 사용</option></select></label></>}
      <button className="ws-primary" onClick={() => open(form === "import" ? undefined : "import")}>자료 가져오기</button><button onClick={() => open(form === "add" ? undefined : "add")}>직접 등록</button></div>
    {form === "import" && <ImportForm changed={reload} close={() => open(undefined)}/>}
    {form === "add" && <AddForm changed={id => { open(undefined); select(id); reload(); }} close={() => open(undefined)}/>}
    <Notice error={error} reload={reload}/>
    {view === "map" ? <><Topology open={select}/>{detail}</> : !data ? !error && <p role="status">자산을 읽고 있습니다…</p> : <div className={(selected ? "net-split wide" : "") + (stale ? " net-stale" : "")}>
      <section className="ws-card"><small>전체 {count(data.counts.total)}대 · 관리 {count(data.counts.managed)} · 미확인 {count(data.counts.unmanaged)} · 신뢰 {count(data.counts.trusted)} · 관측 기록 없음 {count(data.counts.never_observed)}</small>
        {!data.items.length ? <p>{data.counts.total ? "조건에 맞는 자산이 없습니다." : "등록된 자산이 없습니다. DHCP 임대 목록이나 장비 목록을 가져오거나 로그 수집을 시작하세요."}</p> :
          <div className="net-table"><table><thead><tr><th>자산</th><th>IP / MAC</th>{!selected && <><th>유형 · 그룹</th><th>최초 관측</th></>}<th>마지막 관측</th>{!selected && <th>출처</th>}</tr></thead>
            <tbody>{data.items.map(a => <tr key={a.id} aria-selected={selected === a.id}>
              <td><button className="net-link" onClick={() => select(a.id)}>{a.name}</button><span className={"net-tag " + (a.trusted ? "state-reviewed" : a.managed ? "main" : "unmanaged")}>{a.trusted ? "신뢰" : a.managed ? "관리" : "미확인"}</span></td>
              <td className="num">{a.ip[0] ?? "IP 없음"}{a.ip.length > 1 && ` 외 ${a.ip.length - 1}`}<small>{a.mac[0] ?? "MAC 없음"}</small></td>
              {!selected && <><td>{a.type ?? "미상"}<small>{a.area ?? "그룹 미지정"}</small></td><td>{when(a.first_seen)}</td></>}<td>{when(a.last_seen)}</td>
              {!selected && <td>{a.sources[0] ? <>{sourceName(a.sources[0].name)}{a.sources.length > 1 && ` 외 ${a.sources.length - 1}`} <Tag nature={a.sources[0].nature}/></> : "미상"}</td>}</tr>)}</tbody></table></div>}
        {data.total > data.size && <nav className="log-pages" aria-label="자산 페이지"><button disabled={page === 1} onClick={() => setPage(page - 1)}>이전</button><span>{page}쪽 / {count(data.total)}대</span>
          <button disabled={page * data.size >= data.total} onClick={() => setPage(page + 1)}>다음</button></nav>}</section>
      {detail}</div>}
  </>;
}
