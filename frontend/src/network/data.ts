import { useCallback, useEffect, useRef, useState } from "react";
import { writeHeaders } from "../api";

export type Nature = "actual" | "synthetic";
export type Interface = {
  id: string; name: string; description: string; status: string; main: boolean; mac: string | null; ipv4: string[]; ipv6: string[];
  gateways: string[]; speed: number | null; rx_bytes: number | null; tx_bytes: number | null; rx_rate: number | null; tx_rate: number | null;
  rx_errors: number | null; tx_errors: number | null; rx_drops: number | null; tx_drops: number | null; unavailable: string[];
};
export type Health = {
  running: boolean; started_at: number; last_pass_at: number | null; interval: number; pass_ms: number; failures: number; unsaved_minutes: number;
  cpu_percent: number | null; memory_bytes: number | null;
  storage: { file_bytes: number; used_bytes: number; reusable_bytes: number; events: number };
};
export type Identity = { kind: string; value: string; source: string; first_seen: number; last_seen: number; current: boolean };
export type Asset = {
  id: string; name: string; type: string | null; area: string | null; note: string; trusted: boolean; managed: boolean; origin: string;
  first_seen: number | null; last_seen: number | null; basis: string | null; ip: string[]; mac: string[]; identities: Identity[];
  sources: { name: string; nature: Nature; first_seen: number; last_seen: number }[];
};
export type NetEvent = {
  id: number; at: number; kind: string; action: string | null; src: string | null; dst: string | null; port: number | null;
  proto: string | null; sent: number | null; returned: number | null; file: string; line: number | null;
};
export type AssetDetail = Asset & {
  events: NetEvent[]; alerts: { id: string; type: string; title: string; status: string; last_at: number }[]; duplicates: { id: string; name: string; ip: string }[];
};
export type Alert = {
  id: string; type: string; title: string; asset_id: string | null; asset: string | null; trusted: boolean; source: string | null; nature: Nature;
  first_at: number; last_at: number; count: number; status: "open" | "reviewed" | "dismissed"; note: string; observed: string; criteria: string;
  reason: string; advice: string; evidence_count: number;
  evidence: { at: number; text: string; file?: string; line?: number | null; position?: number; event?: number }[];
};
export type Source = {
  id: string; name: string; folder: string; pattern: string; kind: string; nature: Nature; state: "running" | "paused" | "stopped";
  silent_minutes: number; last_data_at: number | null; last_poll_at: number | null; error: string | null; silent: boolean;
  events: number; excluded: number; duplicates: number; pending: { bytes: number; files: number; skipped: number; unreadable: number } | null;
  files: { name: string; size: number; offset: number; line: number | null; rotated: boolean }[];
};

export async function net<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch("/api/offline-logs/network" + path, {
    credentials: "same-origin", cache: "no-store",
    ...(body === undefined ? {} : { method: "POST", headers: writeHeaders(), body: JSON.stringify(body) }),
  });
  if (response.ok) return response.json() as Promise<T>;
  if (response.status === 401) throw new Error("로그인 시간이 지났습니다. 새로고침 후 다시 인증하세요. 수집은 계속됩니다.");
  const detail = (await response.json().catch(() => null))?.detail;
  throw new Error(typeof detail === "string" && /[가-힣]/.test(detail) ? detail : response.status === 422 ? "입력한 값을 확인하세요."
    : response.status === 404 ? "항목을 찾을 수 없습니다. 목록을 새로고침하세요." : "요청을 처리하지 못했습니다.");
}

/** Keep the last good data on screen, and pause while the browser tab is hidden. */
export function usePoll<T>(path: string | null, seconds = 5) {
  const [state, setState] = useState<{ path: string; data: T }>();
  const [error, setError] = useState("");
  const [turn, setTurn] = useState(0);
  const reload = useCallback(() => setTurn(n => n + 1), []);
  const latest = useRef(0);
  useEffect(() => {
    if (!path) return;
    let live = true, timer: number | undefined;
    async function load() {
      window.clearTimeout(timer);
      if (document.hidden) return;
      const request = ++latest.current;
      try {
        const data = await net<T>(path!);
        if (live && request === latest.current) { setState({ path: path!, data }); setError(""); }
      } catch (cause) {
        if (live && request === latest.current) setError(cause instanceof Error && !(cause instanceof TypeError) ? cause.message : "로컬 서버에 연결할 수 없습니다. 실행 창을 확인하세요.");
      }
      if (live && seconds) { window.clearTimeout(timer); timer = window.setTimeout(load, seconds * 1000); }
    }
    void load();
    document.addEventListener("visibilitychange", load);
    return () => { live = false; window.clearTimeout(timer); document.removeEventListener("visibilitychange", load); };
  }, [path, seconds, turn]);
  return { data: state?.data, stale: !!state && state.path !== path, error, reload };
}
export const natureName: Record<Nature, string> = { actual: "실제 자료", synthetic: "합성 자료" };
export const sourceName = (name: string) => name === "manual" ? "직접 등록" : name.startsWith("import:") ? "가져오기 · " + name.slice(7) : name;
