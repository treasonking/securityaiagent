import assert from "node:assert/strict";
import test from "node:test";
import { firstFinding, logNotice, restoreLog, selection } from "../src/log-selection.js";

const id = "log_" + "1".repeat(32);
const result = (alerts, deferred, status = "completed", total_lines = 8) =>
  ({ analysis_id: id, status, summary: { alerts, deferred, total_lines } });

test("reload restores the analysis, section, selected finding and evidence page only", () => {
  const saved = selection(id, "deferred", 2, 24, 3);
  assert.deepEqual(restoreLog(JSON.stringify({ ...saved, event_ids: ["private"] })), saved);
});

test("invalid storage and out-of-scope selections cannot become API paths", () => {
  for (const value of [null, "{", "false", ...[
    selection("../another"), selection(id, "other"), selection(id, "alerts", 0),
    selection(id, "alerts", 1, -1), selection(id, "alerts", 1, 1, "3"),
  ].map(item => JSON.stringify(item))]) {
    assert.equal(restoreLog(value), null);
  }
});

test("open the first available alert or hold without treating no alerts as safe", () => {
  assert.deepEqual(firstFinding(result(3, 3)), selection(id));
  assert.deepEqual(firstFinding(result(0, 3)), selection(id, "deferred"));
  assert.equal(logNotice(result(0, 3)), "적용한 규칙에서 경보 0건");
  assert.equal(logNotice(result(3, 3)), "");
});

test("no valid rows has its own explanation even when there are zero findings", () => {
  assert.match(logNotice(result(0, 0, "invalid")), /모든 행이 제외/);
  assert.match(logNotice(result(0, 0, "invalid", 0)), /빈 파일/);
});
