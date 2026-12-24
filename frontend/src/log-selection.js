// Only coordinates of a saved observation may survive a reload in this tab.
export function selection(id, section = "alerts", page = 1, number = 1, evidencePage = 1) {
  return { id, section, page, number, evidencePage };
}

export function restoreLog(value) {
  try {
    const row = JSON.parse(value);
    if (!row || typeof row.id !== "string" || !/^log_[0-9a-f]{32}$/.test(row.id)
      || !["alerts", "deferred"].includes(row.section)
      || ![row.page, row.number, row.evidencePage].every(n => Number.isSafeInteger(n) && n > 0 && n <= 1000000)) {
      return null;
    }
    return selection(row.id, row.section, row.page, row.number, row.evidencePage);
  } catch {
    return null;
  }
}

export function firstFinding(row) {
  return selection(row.analysis_id, row.summary.alerts === 0 && row.summary.deferred > 0 ? "deferred" : "alerts");
}

export function logNotice(row) {
  if (row.status === "invalid") {
    return row.summary.total_lines === 0 ? "빈 파일입니다. 분석할 행이 없습니다." : "모든 행이 제외되어 분석할 수 없습니다.";
  }
  return row.summary.alerts === 0 ? "적용한 규칙에서 경보 0건" : "";
}
