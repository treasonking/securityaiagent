// Pure display helpers. Missing measurements stay null and are never interpolated.
export function bytes(value) {
  if (value === null || value === undefined) return "확인 불가";
  let size = value;
  for (const unit of ["B", "KB", "MB", "GB", "TB"]) {
    if (size < 1000 || unit === "TB") return (unit === "B" ? Math.round(size).toLocaleString() : size.toFixed(size < 10 ? 2 : 1)) + " " + unit;
    size /= 1000;
  }
}
export function rate(value) {
  return value === null || value === undefined ? "측정 전" : bytes(value) + "/s";
}
export function count(value) {
  return value === null || value === undefined ? "확인 불가" : value.toLocaleString();
}
export function when(seconds) {
  if (!seconds) return "기록 없음";
  return new Date(seconds * 1000).toLocaleString("ko-KR", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}
export function axisTime(seconds, span) {
  return new Date(seconds * 1000).toLocaleString("ko-KR", span > 86400 ? { month: "numeric", day: "numeric", hour: "2-digit", hour12: false }
    : { hour: "2-digit", minute: "2-digit", ...(span <= 600 ? { second: "2-digit" } : {}), hour12: false });
}
/** Clean tick values from zero to at least the maximum. */
export function ticks(max, whole = false) {
  if (!(max > 0)) return [0, 1];
  const power = 10 ** Math.floor(Math.log10(max / 3));
  let step = [1, 2, 5, 10].map(n => n * power).find(s => max / s <= 4) ?? 10 * power;
  if (whole) step = Math.max(1, Math.ceil(step));
  const result = [];
  for (let n = 0; ; n++) {
    result.push(Number((n * step).toPrecision(12)));
    if (n * step >= max) return result;
  }
}
/** Consecutive measured points only. A break longer than two steps, or a null, starts a new segment. */
export function segments(points, key, step) {
  const result = [];
  let current = [];
  for (const point of points) {
    const last = current.at(-1);
    if (point[key] === null || point[key] === undefined || (last && point.t - last.t > step * 2.5)) {
      if (current.length) result.push(current);
      current = [];
    }
    if (point[key] !== null && point[key] !== undefined) current.push(point);
  }
  if (current.length) result.push(current);
  return result;
}
export function nearest(points, t) {
  return points.reduce((best, p) => !best || Math.abs(p.t - t) < Math.abs(best.t - t) ? p : best, null);
}
export function customRange(start, end) {
  const from = Math.floor(new Date(start).getTime() / 1000), to = Math.floor(new Date(end).getTime() / 1000);
  if (!Number.isFinite(from) || !Number.isFinite(to)) return { error: "시작과 종료 시각을 입력하세요." };
  if (from >= to) return { error: "종료 시각이 시작보다 늦어야 합니다." };
  if (to - from > 31 * 86400) return { error: "최대 31일까지 조회할 수 있습니다." };
  return { start: from, end: to };
}
const PITCH_X = 168, PITCH_Y = 86, PAD = 18, HEAD = 34, GAP = 22;
/** Deterministic group boxes. Position carries no meaning beyond group membership. */
export function layout(nodes, width) {
  const groups = new Map();
  const rank = { external: 0, gateway: 1, local: 2, asset: 3 };
  for (const node of nodes) {
    const key = node.kind === "external" ? "외부" : node.group ?? "그룹 미확인";
    groups.set(key, [...(groups.get(key) ?? []), node]);
  }
  const order = [...groups].sort(([a], [b]) => (a === "외부" ? -1 : b === "외부" ? 1 : 0) || (a === "그룹 미확인" ? 1 : b === "그룹 미확인" ? -1 : a.localeCompare(b)));
  const boxes = [], place = {};
  let x = 0, y = 0, row = 0;
  for (const [name, members] of order) {
    members.sort((a, b) => rank[a.kind] - rank[b.kind] || Number(b.managed) - Number(a.managed) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
    const fit = Math.max(1, Math.floor((width - PAD * 2) / PITCH_X));
    const columns = Math.min(fit, Math.max(1, Math.ceil(Math.sqrt(members.length * 1.8))));
    const w = Math.min(width, columns * PITCH_X + PAD * 2), h = Math.ceil(members.length / columns) * PITCH_Y + HEAD + PAD;
    if (x && x + w > width) { x = 0; y += row + GAP; row = 0; }
    boxes.push({ name, x, y, w, h, count: members.length });
    members.forEach((node, i) => {
      place[node.id] = { x: x + PAD + (i % columns) * PITCH_X + PITCH_X / 2, y: y + HEAD + Math.floor(i / columns) * PITCH_Y + 26 };
    });
    x += w + GAP;
    row = Math.max(row, h);
  }
  return { boxes, place, height: y + row };
}
export const tabs = { overview: "Overview", assets: "Assets", traffic: "Traffic", alerts: "Alerts", cases: "Incidents · 사건", log: "Log Analysis", settings: "Monitoring Settings" };
export function restoreTab(value) {
  return typeof value === "string" && Object.hasOwn(tabs, value) ? value : "overview";
}
export function fileFormat(name) {
  const lower = name.toLowerCase();
  return lower.endsWith(".csv") || lower.endsWith(".txt") ? "csv" : lower.endsWith(".log") ? "zeek" : "json";
}
