export function filtered(rows, conditions) {
  return rows.filter(r => Object.entries(conditions).every(([field, value]) =>
    !value || (field === "date" ? r.started?.slice(0,10) : r[field]) === value));
}
export function selectionKey(runs, cursor, range, monitoring) {
  return {
    workspace: true, runs, analysis: cursor?.id ?? null,
    number: cursor?.section === "alerts" ? cursor.number : 1,
    start: range[0] || null, end: range[1] || null,
    ...(monitoring ? { monitoring } : {}),
  };
}
export function restoreRuns(value) {
  try {
    const ids = JSON.parse(value);
    if (Array.isArray(ids) && ids.length <= 2 && new Set(ids).size === ids.length &&
        ids.every(k => typeof k === "string" && /^(?:run_|http-|adapter-)[0-9a-f]{32}$/.test(k))) return ids;
  } catch { /* No persisted selection */ }
  return [];
}
