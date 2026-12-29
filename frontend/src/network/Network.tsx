import { useState, type ReactNode } from "react";
import { Alerts } from "./Alerts";
import { Assets } from "./Assets";
import { MonitorSettings } from "./MonitorSettings";
import { Traffic } from "./Traffic";
import { natureName, usePoll, type Health, type Interface, type Nature, type Source } from "./data";
import { bytes, count, rate, tabs, when, type Tab } from "./net.js";
import "./network.css";

export type Go = (tab: Tab, id?: string) => void;
const statuses: Record<string, string> = { up: "연결됨", down: "연결 안 됨", dormant: "대기", not_present: "장치 없음", testing: "검사 중", lower_down: "하위 장치 연결 안 됨" };

export function Notice({ error, reload }: { error: string; reload: () => void }) {
  return error ? <p className="log-alert" role="alert">{error} 마지막으로 받은 값을 표시합니다. <button onClick={reload}>다시 조회</button></p> : null;
}
export const Tag = ({ nature }: { nature: Nature }) => <span className={"net-tag " + nature}>{natureName[nature]}</span>;

type Overview = {
  now: number; health: Health;
  local: { supported: boolean; error: string | null; started_at: number | null; updated_at: number | null; interfaces: Interface[] };
  assets: { total: number; managed: number; unmanaged: number; trusted: number; seen_hour: number; new_open: number };
  alerts: { day: number; open: number };
  sources: Pick<Source, "id" | "name" | "state" | "kind" | "nature" | "silent" | "error" | "last_data_at">[];
};

function Home({ go }: { go: Go }) {
  const { data, error, reload } = usePoll<Overview>("/overview");
  if (!data) return error ? <Notice error={error} reload={reload}/> : <p role="status">네트워크 상태를 읽고 있습니다…</p>;
  const { local, health } = data;
  const main = local.interfaces.filter(i => i.main);
  const sum = (key: "rx_rate" | "tx_rate") => main.some(i => i[key] !== null) ? main.reduce((n, i) => n + (i[key] ?? 0), 0) : null;
  const bad = data.sources.filter(s => s.state === "running" && (s.silent || s.error));
  return <>
    <Notice error={error} reload={reload}/>
    <section className="ws-card" aria-label="이 PC">
      <div className="ws-line"><h2>이 PC</h2><small>{health.interval}초마다 갱신 · 마지막 갱신 {when(local.updated_at)}</small></div>
      {local.error && <p className="log-alert" role="alert">인터페이스 정보 확인 불가 · {local.error}</p>}
      <div className="net-figures">
        <div><span>현재 수신</span><strong>{rate(sum("rx_rate"))}</strong></div>
        <div><span>현재 송신</span><strong>{rate(sum("tx_rate"))}</strong></div>
        <div><span>기본 게이트웨이</span><strong className="net-small">{main.flatMap(i => i.gateways).join(", ") || "확인되지 않음"}</strong></div>
        <div><span>관측 시작</span><strong className="net-small">{when(local.started_at)}</strong></div>
      </div>
      <small>기본 게이트웨이가 있는 연결만 합산합니다. 다른 장비의 트래픽은 포함하지 않습니다.</small>
      <div className="net-table"><table><thead><tr><th>인터페이스</th><th>상태</th><th>IPv4 / IPv6</th><th>초당 수신 / 송신</th><th>누적 수신 / 송신</th><th>오류 / 드롭</th></tr></thead>
        <tbody>{[...main, ...local.interfaces.filter(i => !i.main)].map(i => <tr key={i.id}>
          <td><b>{i.name}</b>{i.main && <span className="net-tag main">주 연결</span>}<small>{i.description}</small></td>
          <td>{statuses[i.status] ?? "확인 불가"}<small>{i.speed && i.status === "up" ? (i.speed / 1e6).toLocaleString() + " Mbps" : ""}</small></td>
          <td>{i.ipv4.join(", ") || "IPv4 없음"}<small>{i.ipv6.join(", ") || "IPv6 없음"}</small></td>
          <td className="num">{rate(i.rx_rate)}<br/>{rate(i.tx_rate)}</td><td className="num">{bytes(i.rx_bytes)}<br/>{bytes(i.tx_bytes)}</td>
          <td className="num">{i.rx_errors === null || i.tx_errors === null ? "확인 불가" : count(i.rx_errors + i.tx_errors)}<br/>
            {i.rx_drops === null || i.tx_drops === null ? "확인 불가" : count(i.rx_drops + i.tx_drops)}</td></tr>)}</tbody></table></div>
      {!local.interfaces.length && !local.error && <p>표시할 네트워크 인터페이스가 없습니다.</p>}
    </section>
    <div className="net-cards">
      <section className="ws-card"><h2>관리 네트워크</h2>
        <div className="net-figures"><div><span>자산</span><strong>{count(data.assets.total)}</strong></div><div><span>미확인 장비</span><strong>{count(data.assets.unmanaged)}</strong></div>
          <div><span>최근 1시간 관측</span><strong>{count(data.assets.seen_hour)}</strong></div></div>
        <button onClick={() => go("assets")}>{data.assets.total ? "자산 보기" : "자산 자료 가져오기"}</button></section>
      <section className="ws-card"><h2>모니터링 경보</h2>
        <div className="net-figures"><div><span>검토 전</span><strong>{count(data.alerts.open)}</strong></div><div><span>최근 24시간</span><strong>{count(data.alerts.day)}</strong></div>
          <div><span>신규 장비</span><strong>{count(data.assets.new_open)}</strong></div></div>
        <button onClick={() => go("alerts")}>경보 검토</button></section>
      <section className="ws-card"><h2>로그 수집</h2>
        {!data.sources.length ? <p>등록한 로그가 없습니다. 이 PC의 인터페이스만 측정하고 있습니다.</p> :
          <ul className="net-sources">{data.sources.slice(0, 6).map(s => <li key={s.id}><b>{s.name}</b> <Tag nature={s.nature}/>
            <small>{s.state === "paused" ? "일시정지" : s.state === "stopped" ? "종료" : s.error ?? (s.silent ? "새 기록 없음" : "수집 중")}</small></li>)}</ul>}
        {bad.length > 0 && <p className="log-alert">확인이 필요한 출처 {bad.length}개</p>}
        <button onClick={() => go("settings")}>모니터링 설정</button></section>
    </div>
    <p className="net-foot">수집기 {health.running ? "동작 중" : "중지됨"} · CPU {health.cpu_percent === null ? "측정 전" : health.cpu_percent + "%"} · 메모리 {bytes(health.memory_bytes)} · DB {bytes(health.storage.file_bytes)}</p>
  </>;
}

import { IncidentDesk, type AskPeriod } from "./IncidentDesk";

type Props = { askPeriod: AskPeriod; tab: Tab; focus?: string; go: Go; ask: (alert: string | null, question?: string) => void; log: ReactNode };

export default function Network({ tab, focus, go, ask, askPeriod, log }: Props) {
  return <>
    <nav className="net-tabs" aria-label="네트워크 분석 하위 메뉴">{(Object.keys(tabs) as Tab[]).map(key =>
      <button key={key} aria-current={tab === key ? "page" : undefined} onClick={() => go(key)}>{tabs[key]}</button>)}</nav>
    {tab === "log" ? log : <div className="net-view">
      {tab === "overview" && <Home go={go}/>}
      {tab === "assets" && <Assets key={focus} focus={focus} go={go}/>}
      {tab === "traffic" && <Traffic/>}
      {tab === "alerts" && <Alerts key={focus} focus={focus} go={go} ask={ask}/>}
      {tab === "cases" && <IncidentDesk key={focus} focus={focus} go={go} ask={askPeriod}/>}
      {tab === "settings" && <MonitorSettings/>}
    </div>}
  </>;
}

export function useNetworkTab(initial: Tab) {
  const [place, setPlace] = useState<{ tab: Tab; focus?: string }>({ tab: initial });
  const go: Go = (tab, focus) => {
    sessionStorage.setItem("net-tab", tab);
    setPlace({ tab, focus });
    document.querySelector(".log-main")?.scrollTo(0, 0);
  };
  return { ...place, go };
}
