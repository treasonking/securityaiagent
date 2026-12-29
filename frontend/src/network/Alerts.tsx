import { useEffect, useState } from "react";
import { net, usePoll, type Alert } from "./data";
import { count, when } from "./net.js";
import { Notice, Tag, type Go } from "./Network";

type Listing = { items: Alert[]; total: number; page: number; size: number; open: number; types: Record<string, string> };
const states = { open: "검토 전", reviewed: "검토 완료", dismissed: "해당 없음" };

function Detail({ alert, go, ask, changed }: { alert: Alert; go: Go; ask: (id: string, question?: string) => void; changed: () => void }) {
  const [note, setNote] = useState(alert.note);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState("");
  async function act(path: string, body: unknown, message: string) {
    setBusy(true); setProblem(""); setSaved("");
    try { await net(path, body); setSaved(message); changed(); }
    catch (cause) { setProblem(cause instanceof Error ? cause.message : "저장하지 못했습니다."); }
    finally { setBusy(false); }
  }
  async function register(){
    setBusy(true); setProblem("");
    try{
      const item=await net<{id:string}>("/cases",{alert_id:alert.id});
      go("cases",item.id);
    }catch(e){setProblem(e instanceof Error?e.message:"사건을 등록하지 못했습니다.");}
    finally{setBusy(false);}
  }
  const url = "/alerts/" + alert.id;
  return <article className="ws-card net-detail" aria-label="경보 상세">
    <div className="ws-line"><h2>{alert.title}</h2><span><Tag nature={alert.nature}/> <span className={"net-tag state-" + alert.status}>{states[alert.status]}</span></span></div>
    <dl><dt>관측값</dt><dd>{alert.observed}</dd><dt>판단 기준</dt><dd>{alert.criteria}</dd>
      {alert.reason && <><dt>해석 범위</dt><dd>{alert.reason}</dd></>}
      <dt>발생 시각</dt><dd>{when(alert.first_at)}{alert.last_at !== alert.first_at && " ~ " + when(alert.last_at)}{alert.count > 1 && ` · ${alert.count}회 반복`}</dd>
      <dt>관련 장비</dt><dd>{alert.asset_id && alert.asset ? <button onClick={() => go("assets", alert.asset_id!)}>{alert.asset} 상세 열기</button> : "연결된 자산 없음"}</dd>
      <dt>자료 출처</dt><dd>{alert.source ?? "이 PC 또는 가져온 자료"}</dd>
      <dt>권장 조치</dt><dd>{alert.advice}</dd></dl>
    <details open><summary>근거 이벤트 · {count(alert.evidence_count)}건{alert.evidence_count > alert.evidence.length && ` 중 ${alert.evidence.length}건 표시`}</summary>
      <ol className="net-evidence">{alert.evidence.map((e, i) => <li key={i}><b>{when(e.at)}</b> {e.text}
        {e.file && <small>{e.file} · {e.line ? e.line + "행" : "위치 " + count(e.position)} · 이벤트 #{e.event}</small>}</li>)}</ol>
      {!alert.evidence.length && <p>개별 이벤트가 없는 상태 경보입니다.</p>}</details>
    <label className="net-note">메모<textarea value={note} maxLength={2000} rows={3} onChange={e => { setNote(e.target.value); setSaved(""); }}/></label>
    <div className="net-actions">
      <button disabled={busy || note === alert.note} onClick={() => void act(url, { note }, "메모를 저장했습니다.")}>메모 저장</button>
      {alert.status !== "reviewed" && <button className="ws-primary" disabled={busy} onClick={() => void act(url, { status: "reviewed", note }, "검토 완료로 표시했습니다.")}>검토 완료</button>}
      {alert.status === "open" ? <button disabled={busy} onClick={() => void act(url, { status: "dismissed", note }, "해당 없음으로 표시했습니다.")}>해당 없음</button>
        : <button disabled={busy} onClick={() => void act(url, { status: "open" }, "검토 전으로 되돌렸습니다.")}>검토 전으로</button>}
      {alert.type === "new_asset" && alert.asset_id && !alert.trusted &&
        <button disabled={busy} onClick={() => void act("/assets/" + alert.asset_id, { trusted: true }, "신뢰 장비로 등록했습니다.")}>신뢰 장비로 등록</button>}
      <button disabled={busy} onClick={()=>void register()}>사건으로 등록·열기</button>
      <button onClick={() => ask(alert.id, "이 경보가 발생한 이유를 쉽게 설명해줘.")}>AI에게 이유 묻기</button>
    </div>
    {problem && <p className="log-alert" role="alert">{problem}</p>}{saved && <p role="status">{saved}</p>}
  </article>;
}

export function Alerts({ focus, go, ask }: { focus?: string; go: Go; ask: (id: string | null, question?: string) => void }) {
  const [status, setStatus] = useState<"open" | "all" | "reviewed" | "dismissed">(focus ? "all" : "open");
  const [type, setType] = useState("");
  const [page, setPage] = useState(1);
  const [selected, select] = useState<string | undefined>(focus);
  const { data, stale, error, reload } = usePoll<Listing>(`/alerts?status=${status}&page=${page}${type ? "&type=" + type : ""}`);
  // Keep a reviewed alert readable after it leaves the current filter.
  const [kept, keep] = useState<Alert>();
  const pinned=usePoll<Alert>(focus && selected===focus ? "/alerts/"+focus : null,0);
  const found = data?.items.find(a => a.id === selected) ?? (selected===focus ? pinned.data : undefined);
  useEffect(() => { if (found) keep(found); }, [found]);
  const current = found ?? (selected && kept?.id === selected ? kept : undefined);
  // Pin the first alert, so a newer one never replaces what is being read.
  useEffect(() => { if (data?.items[0] && !(focus && selected===focus) && !current && !stale) select(data.items[0].id); }, [data, current, stale]);
  return <>
    <Notice error={error||pinned.error} reload={()=>{reload();pinned.reload();}}/>
    <div className="net-filter"><label>상태<select value={status} onChange={e => { setStatus(e.target.value as typeof status); setPage(1); }}>
      <option value="open">검토 전</option><option value="all">전체</option><option value="reviewed">검토 완료</option><option value="dismissed">해당 없음</option></select></label>
      <label>유형<select value={type} onChange={e => { setType(e.target.value); setPage(1); }}><option value="">전체</option>
        {Object.entries(data?.types ?? {}).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></label>
      <button onClick={() => ask(null, "오늘 발생한 경보를 요약해줘.")}>AI에게 오늘 경보 묻기</button></div>
    {!data ? !error && <p role="status">경보를 읽고 있습니다…</p> : !data.items.length && !current ?
      <section className="ws-card"><h2>{status === "open" ? "검토할 경보가 없습니다" : "조건에 맞는 경보가 없습니다"}</h2>
        <p>등록한 로그와 자산 목록을 비교해 경보를 만듭니다. 수집하지 않은 구간은 판단할 수 없습니다.</p><button onClick={() => go("settings")}>수집 상태 확인</button></section> :
      <div className={"net-split" + (stale ? " net-stale" : "")}>
        <div className="ws-card"><small>{count(data.total)}건</small><div className="net-list">{data.items.map(a => <button key={a.id} aria-pressed={current?.id === a.id} onClick={() => select(a.id)}>
          <b>{a.title}{a.count > 1 && ` · ${a.count}회`}</b><span>{a.asset ?? a.observed}</span><small>{when(a.last_at)} · {states[a.status]} · {a.nature === "synthetic" ? "합성" : "실제"}</small></button>)}
          {!data.items.length && <p>조건에 맞는 경보가 더 없습니다.</p>}</div>
          {data.total > data.size && <nav className="log-pages" aria-label="경보 페이지"><button disabled={page === 1} onClick={() => setPage(page - 1)}>이전</button><span>{page}쪽</span>
            <button disabled={page * data.size >= data.total} onClick={() => setPage(page + 1)}>다음</button></nav>}</div>
        {current && <Detail key={current.id} alert={current} go={go} ask={ask} changed={() => { reload(); pinned.reload(); }}/>}
      </div>}
  </>;
}
