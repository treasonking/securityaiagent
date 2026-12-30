import { useEffect, useRef, useState, type PointerEvent } from "react";
import { axisTime, nearest, segments, ticks, when } from "./net.js";

export type Series = { key: string; label: string; tone: 1 | 2 };
type Point = { t: number } & Record<string, number | null>;
type Props = {
  title: string; note?: string; points: Point[]; series: Series[]; start: number; end: number; step: number;
  format: (value: number | null | undefined) => string; kind?: "line" | "bar"; whole?: boolean; empty: string;
};
const H = 190, LEFT = 74, RIGHT = 14, TOP = 12, BOTTOM = 26;

function useWidth() {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(520);
  useEffect(() => {
    if (!box.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.round(entry.contentRect.width))));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);
  return { box, width };
}

/** One measure and one axis per chart. Gaps in collection remain visible gaps. */
export function TimeChart({ title, note, points, series, start, end, step, format, kind = "line", whole, empty }: Props) {
  const { box, width } = useWidth();
  const [active, setActive] = useState<Point | null>(null);
  const measured = points.filter(p => series.some(s => p[s.key] !== null && p[s.key] !== undefined));
  const scale = ticks(Math.max(0, ...measured.flatMap(p => series.map(s => p[s.key] ?? 0))), whole);
  const top = scale.at(-1)!;
  const span = Math.max(1, end - start);
  const x = (t: number) => LEFT + (Math.min(Math.max(t, start), end) - start) / span * (width - LEFT - RIGHT);
  const y = (v: number) => H - BOTTOM - v / top * (H - TOP - BOTTOM);
  const slot = step / span * (width - LEFT - RIGHT);
  const bar = Math.max(1.5, Math.min(24, (slot - 2) / series.length - 2));
  const at = (p: Point) => kind === "bar" ? p.t + step / 2 : p.t;
  const shown = active && measured.includes(active) ? active : active && nearest(measured, active.t);
  function move(event: PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const t = start + ((event.clientX - rect.left) * width / rect.width - LEFT) / (width - LEFT - RIGHT) * span;
    setActive(nearest(measured, kind === "bar" ? t - step / 2 : t));
  }
  function key(name: string) {
    const index = shown ? measured.indexOf(shown) : measured.length - 1;
    const next = name === "ArrowLeft" ? index - 1 : name === "ArrowRight" ? index + 1 : null;
    if (next !== null && measured[next]) setActive(measured[next]);
  }
  const labels = width < 420 ? 3 : 5;
  return <figure className="net-chart">
    <figcaption><div><b>{title}</b>{note && <small>{note}</small>}</div>
      {series.length > 1 && <span className="net-legend">{series.map(s => <span key={s.key} data-tone={s.tone}>{s.label}</span>)}</span>}</figcaption>
    <div ref={box} className="net-plot">
      {!measured.length ? <p className="net-empty">{empty}</p> : <>
        <svg width={width} height={H} viewBox={`0 0 ${width} ${H}`} role="img" tabIndex={0} aria-label={`${title}. 좌우 화살표로 값을 확인합니다.`}
          onPointerMove={move} onPointerLeave={() => setActive(null)} onBlur={() => setActive(null)}
          onFocus={() => setActive(measured.at(-1) ?? null)} onKeyDown={e => key(e.key)}>
          {scale.map(v => <g key={v}><line className="net-grid" x1={LEFT} x2={width - RIGHT} y1={y(v)} y2={y(v)}/>
            <text x={LEFT - 8} y={y(v) + 4} textAnchor="end">{format(v)}</text></g>)}
          {Array.from({ length: labels }, (_, i) => start + span * i / (labels - 1)).map((t, i) =>
            <text key={i} x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === labels - 1 ? "end" : "middle"}>{axisTime(t, span)}</text>)}
          {shown && <line className="net-cross" x1={x(at(shown))} x2={x(at(shown))} y1={TOP} y2={H - BOTTOM}/>}
          {kind === "line" ? series.map(s => segments(measured, s.key, step).map((part, i) => part.length === 1
            ? <circle key={s.key + i} data-tone={s.tone} className="net-dot" cx={x(part[0].t)} cy={y(part[0][s.key]!)} r={3}/>
            : <polyline key={s.key + i} data-tone={s.tone} className="net-line" points={part.map(p => `${x(p.t)},${y(p[s.key]!)}`).join(" ")}/>))
            : measured.map(p => series.map((s, i) => {
              const value = p[s.key] ?? 0, height = H - BOTTOM - y(value), r = Math.min(4, height, bar / 2);
              if (!value) return null;
              const left = x(at(p)) - (series.length * (bar + 2) - 2) / 2 + i * (bar + 2), base = H - BOTTOM;
              return <path key={s.key + p.t} data-tone={s.tone} className="net-bar" opacity={shown && shown !== p ? .55 : 1}
                d={`M${left} ${base}v${r - height}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}v${height - r}z`}/>;
            }))}
          {kind === "line" && shown && series.map(s => shown[s.key] !== null && shown[s.key] !== undefined &&
            <circle key={s.key} data-tone={s.tone} className="net-dot" cx={x(shown.t)} cy={y(shown[s.key]!)} r={4.5}/>)}
        </svg>
        {shown && <div className="net-tip" role="status" style={{ left: Math.min(Math.max(x(at(shown)) + 12, 0), Math.max(0, width - 190)) }}>
          {series.map(s => <p key={s.key} data-tone={s.tone}><b>{format(shown[s.key])}</b> {s.label}</p>)}
          <small>{when(shown.t)}</small></div>}
      </>}
    </div>
    {measured.length > 0 && <details><summary>표로 보기 · {measured.length}개 구간</summary><div className="net-table"><table>
      <thead><tr><th>시각</th>{series.map(s => <th key={s.key}>{s.label}</th>)}</tr></thead>
      <tbody>{measured.slice(-200).reverse().map(p => <tr key={p.t}><td>{when(p.t)}</td>{series.map(s => <td key={s.key}>{format(p[s.key])}</td>)}</tr>)}</tbody>
    </table></div></details>}
  </figure>;
}

export function Shares({ title, note, rows, empty }: { title: string; note: string; rows: { name: string; events: number }[]; empty: string }) {
  const total = rows.reduce((sum, row) => sum + row.events, 0);
  return <figure className="net-chart"><figcaption><div><b>{title}</b><small>{note}</small></div></figcaption>
    {!total ? <p className="net-empty">{empty}</p> : <div className="net-shares">{rows.map(row => <div key={row.name}>
      <span>{row.name || "미상"}</span><div><i style={{ width: `${Math.max(.5, row.events / total * 100)}%` }}/></div>
      <b>{(row.events / total * 100).toFixed(1)}%</b><small>{row.events.toLocaleString()}건</small></div>)}</div>}
  </figure>;
}
