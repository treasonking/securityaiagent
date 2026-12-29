import { useEffect, useMemo, useRef, useState } from "react";
import { Notice, Tag, type Go } from "./Network";
import { usePoll, sourceName, type Nature } from "./data";
import { count, layout, when } from "./net.js";

type Node = {
  id: string; name: string; kind: "asset" | "local" | "gateway" | "external"; type: string | null; managed: boolean; trusted: boolean; ip: string[];
  first_seen: number | null; last_seen: number | null; group: string | null; group_basis: string | null; alerts: number; fresh: boolean; sources: { name: string; nature: Nature }[];
};
type Edge = { src: string; dst: string; source: string; nature: Nature; first_seen: number | null; last_seen: number | null; events: number; answered: number; basis: string };
type Graph = { nodes: Node[]; edges: Edge[]; total: number; limit: number };
const fit = (text: string, size: number) => text.length > size ? text.slice(0, size - 1) + "…" : text;

export function Topology({ open }: { open: (id: string) => void; go?: Go }) {
  const { data, error, reload } = usePoll<Graph>("/topology", 15);
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [active, setActive] = useState<string>();
  const ready = !!data;
  useEffect(() => {
    if (!box.current) return;
    const watch = new ResizeObserver(([e]) => setWidth(Math.max(360, Math.floor(e.contentRect.width))));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, [ready]);
  const placed = useMemo(() => data && layout(data.nodes, width), [data, width]);
  if (!data || !placed) return error ? <Notice error={error} reload={reload}/> : <p role="status">구성도를 만들고 있습니다…</p>;
  const node = data.nodes.find(n => n.id === active);
  const linked = data.edges.filter(e => e.src === active || e.dst === active);
  const name = (id: string) => data.nodes.find(n => n.id === id)?.name ?? "표시 범위 밖";
  function pick(n: Node) { setActive(n.id); if (n.id.startsWith("ast_")) open(n.id); }
  const pairs = new Map<string, Edge[]>();
  for (const e of data.edges) { const key = [e.src, e.dst].sort().join("|"); pairs.set(key, [...(pairs.get(key) ?? []), e]); }
  return <section className="ws-card net-topology"><Notice error={error} reload={reload}/>
    <div className="ws-line"><h2>네트워크 구성도</h2><div className="net-key"><span className="managed">관리 자산</span><span className="unmanaged">미확인 장비</span><span className="fresh">신규 관측</span></div></div>
    <p>선은 저장된 통신 기록 또는 이 PC의 게이트웨이 설정에서 확인된 관계입니다. 기록에 없는 연결은 그리지 않습니다.</p>
    {data.total > data.limit && <p className="log-reason">자산 {count(data.total)}대 중 경보, 관리 상태, 최근 관측 순으로 {data.limit}대를 표시합니다.</p>}
    <div ref={box} className="net-map"><svg width={width} height={placed.height} viewBox={`0 0 ${width} ${placed.height}`} role="group" aria-label={`장비 ${data.nodes.length}개, 확인된 관계 ${data.edges.length}개`}>
      {placed.boxes.map(b => <g key={b.name}><rect className="net-group" x={b.x} y={b.y} width={b.w} height={b.h} rx={12}/>
        <text className="net-group-name" x={b.x + 14} y={b.y + 21}>{fit(b.name, Math.floor(b.w / 11))} · {b.count}</text></g>)}
      {[...pairs].map(([key, edges]) => {
        const a = placed.place[edges[0].src], b = placed.place[edges[0].dst];
        if (!a || !b) return null;
        const on = !active || edges[0].src === active || edges[0].dst === active;
        const bend = a.y === b.y && Math.abs(a.x - b.x) > 180 ? 34 : 0;
        return <path key={key} className="net-edge" opacity={on ? 1 : .15} d={`M${a.x} ${a.y}Q${(a.x + b.x) / 2} ${(a.y + b.y) / 2 - bend} ${b.x} ${b.y}`}>
          <title>{name(edges[0].src)} ↔ {name(edges[0].dst)} · {edges[0].basis}</title></path>;
      })}
      {data.nodes.map(n => {
        const p = placed.place[n.id];
        return <g key={n.id} className={`net-node ${n.kind} ${n.managed ? "managed" : "unmanaged"}${n.fresh ? " fresh" : ""}`} transform={`translate(${p.x} ${p.y})`}
          role="button" tabIndex={0} aria-pressed={active === n.id} aria-label={`${n.name}, ${n.managed ? "관리 자산" : "미확인"}, 검토 전 경보 ${n.alerts}건`}
          onClick={() => pick(n)} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(n); } }}>
          <rect x={-78} y={-24} width={156} height={64} rx={8} className="net-hit"/>
          {n.kind === "gateway" || n.kind === "external" ? <rect x={-13} y={-13} width={26} height={26} rx={6} className="net-mark"/> : <circle r={13} className="net-mark"/>}
          <text y={4} textAnchor="middle" className="net-glyph">{n.kind === "local" ? "PC" : n.kind === "gateway" ? "GW" : n.kind === "external" ? "WAN" : n.managed ? "" : "?"}</text>
          <text y={29} textAnchor="middle">{fit(n.name, 17)}</text>
          {n.ip[0] && n.ip[0] !== n.name && <text y={43} textAnchor="middle" className="net-sub">{fit(n.ip[0], 21)}</text>}
          {n.alerts > 0 && <g transform="translate(14 -13)"><circle r={9} className="net-count"/><text y={4} textAnchor="middle" className="net-glyph">{n.alerts > 9 ? "9+" : n.alerts}</text></g>}
        </g>;
      })}
    </svg></div>
    {node && <div className="net-picked" role="status"><div className="ws-line"><h3>{node.name}</h3><span>{node.id.startsWith("ast_") && <button onClick={() => document.querySelector(".net-detail")?.scrollIntoView({ block: "start" })}>상세와 메모 ↓</button>} <button onClick={() => setActive(undefined)}>선택 해제</button></span></div>
      <p>{node.kind === "external" ? "공인 주소 상대를 하나로 묶었습니다. 개별 외부 장비를 뜻하지 않습니다." : `${node.managed ? "관리 자산" : "미확인 장비"} · ${node.ip.join(", ") || "주소 미기록"} · 검토 전 경보 ${node.alerts}건`}</p>
      {node.kind !== "external" && <p>그룹 {node.group ? `${node.group} (${node.group_basis})` : "미확인"} · 최초 관측 {when(node.first_seen)} · 마지막 관측 {when(node.last_seen)}</p>}
      <p>{node.sources.map(s => <span key={s.name}>{sourceName(s.name)} <Tag nature={s.nature}/> </span>)}</p>
      <h3>확인된 관계 {linked.length}건</h3>
      <ul>{linked.slice(0, 30).map((e, i) => <li key={i}>{name(e.src)} → {name(e.dst)} · {e.basis}{e.events > 0 && ` ${count(e.events)}건 (응답 확인 ${count(e.answered)}건) · ${when(e.first_seen)} ~ ${when(e.last_seen)}`} · {e.source} <Tag nature={e.nature}/></li>)}</ul></div>}
  </section>;
}
