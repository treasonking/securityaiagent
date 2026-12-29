import { useState } from "react";
import { Shares, TimeChart } from "./charts";
import { natureName, usePoll, type Nature } from "./data";
import { bytes, count, customRange, rate, when } from "./net.js";
import { Notice } from "./Network";

type Data = {
  start: number; end: number; step: number; natures: Nature[]; protocols: { name: string; events: number }[];
  local: { step: number; points: { t: number; rx: number | null; tx: number | null }[]; volume: { t: number; rx: number; tx: number }[] };
  observed: { t: number; sent: number; returned: number; events: number; devices: number; measured: number }[];
  ingest: { t: number; accepted: number; excluded: number; duplicates: number }[]; alerts: { t: number; count: number }[];
};
const ranges = { "5m": "최근 5분", "30m": "최근 30분", "1h": "최근 1시간", "24h": "최근 24시간", custom: "사용자 지정" };
const unit = (step: number) => step < 60 ? step + "초" : step < 3600 ? step / 60 + "분" : step < 86400 ? step / 3600 + "시간" : step / 86400 + "일";
const percent = (v: number | null | undefined) => v === null || v === undefined ? "자료 없음" : v.toFixed(1) + "%";

export function Traffic() {
  const [range, setRange] = useState<keyof typeof ranges>("1h");
  const [dates, setDates] = useState(["", ""]);
  const [applied, setApplied] = useState("");
  const [problem, setProblem] = useState("");
  const path = range !== "custom" ? "/traffic?range=" + range : applied || null;
  const { data, stale, error, reload } = usePoll<Data>(path, range === "custom" ? 0 : range === "24h" ? 30 : 5);
  function apply() {
    const result = customRange(dates[0], dates[1]);
    setProblem(result.error ?? "");
    if (!result.error) setApplied(`/traffic?range=custom&start=${result.start}&end=${result.end}`);
  }
  const chart = data && { start: data.start, end: data.end, step: data.step };
  const every = data ? unit(data.step) + " 단위" : "";
  return <>
    <div className="net-range" role="group" aria-label="시간 범위">{(Object.keys(ranges) as (keyof typeof ranges)[]).map(key =>
      <button key={key} aria-pressed={range === key} onClick={() => setRange(key)}>{ranges[key]}</button>)}
      {range === "custom" && <form onSubmit={e => { e.preventDefault(); apply(); }}>{["시작", "종료"].map((label, i) => <label key={label}>{label}
        <input type="datetime-local" step={1} value={dates[i]} onChange={e => setDates(dates.map((d, n) => n === i ? e.target.value : d))}/></label>)}
        <button className="ws-primary">조회</button></form>}</div>
    {problem && <p className="log-alert" role="alert">{problem}</p>}
    <Notice error={error} reload={reload}/>
    {!data || !chart ? path && !error && <p role="status">측정값을 읽고 있습니다…</p> : <div className={"net-stack" + (stale ? " net-stale" : "")}>
      <p className="net-foot">{when(data.start)} ~ {when(data.end)} · 이 PC의 시간대</p>
      <section className="ws-card"><h2>이 PC</h2><p>운영체제의 인터페이스 카운터입니다. 아래 관측 로그와 합산하지 않습니다.</p>
        <div className="net-grid2">
          <TimeChart title="송수신 속도" note={unit(data.local.step) + " 간격"} points={data.local.points} {...chart} step={data.local.step} format={rate}
            series={[{ key: "rx", label: "수신", tone: 1 }, { key: "tx", label: "송신", tone: 2 }]} empty="아직 측정한 속도가 없습니다. 측정을 시작하고 잠시 후 표시됩니다."/>
          <TimeChart title="송수신량" note={every} kind="bar" points={data.local.volume} {...chart} format={bytes}
            series={[{ key: "rx", label: "수신", tone: 1 }, { key: "tx", label: "송신", tone: 2 }]} empty="완료된 1분 측정이 아직 없습니다."/>
        </div></section>
      <section className="ws-card"><h2>관측 로그 · 관리 네트워크</h2>
        <p>등록한 로그에 기록된 범위만 집계합니다. {data.natures.length ? "포함된 자료: " + data.natures.map(n => natureName[n]).join(", ") : "이 기간에 해당하는 기록이 없습니다."}</p>
        <div className="net-grid2">
          <TimeChart title="기록된 송수신량" note={every} kind="bar" points={data.observed.filter(p => p.measured > 0)} {...chart} format={bytes}
            series={[{ key: "returned", label: "수신", tone: 1 }, { key: "sent", label: "송신", tone: 2 }]} empty="바이트 수가 있는 흐름 기록이 없습니다."/>
          <TimeChart title="관측 장비 수" note={every} points={data.observed} {...chart} whole format={count}
            series={[{ key: "devices", label: "장비", tone: 1 }]} empty="이 기간에 관측된 장비가 없습니다."/>
          <TimeChart title="경보 발생" note={every} kind="bar" points={data.alerts} {...chart} whole format={count}
            series={[{ key: "count", label: "경보", tone: 1 }]} empty="이 기간에 발생한 경보가 없습니다."/>
          <Shares title="프로토콜 비율" note="프로토콜이 적힌 기록 건수 기준" rows={data.protocols} empty="프로토콜이 적힌 기록이 없습니다."/>
          <TimeChart title="로그 처리량" note={"수집 시각 · " + every} kind="bar" points={data.ingest} {...chart} whole format={count}
            series={[{ key: "accepted", label: "처리한 행", tone: 1 }]} empty="이 기간에 처리한 로그가 없습니다."/>
          <TimeChart title="로그 제외율" note={"수집 시각 · " + every} points={data.ingest.map(p => ({ t: p.t, share: p.accepted + p.excluded ? p.excluded / (p.accepted + p.excluded) * 100 : null }))}
            {...chart} format={percent} series={[{ key: "share", label: "제외한 행", tone: 1 }]} empty="이 기간에 처리한 로그가 없습니다."/>
        </div></section>
    </div>}
  </>;
}
