import assert from "node:assert/strict";
import test from "node:test";
import { citedPosition, latestRequest, modelFailure, sameFinding } from "../src/investigation.js";
import { selection, restoreLog } from "../src/log-selection.js";

const first = "log_" + "1".repeat(32);

test("OpenAI failure messages distinguish credentials, limits and timeout without echoing details", () => {
  assert.match(modelFailure("OPENAI_AUTH"), /API 키/);
  assert.match(modelFailure("OPENAI_LIMIT"), /한도/);
  assert.match(modelFailure("OPENAI_TIMEOUT"), /시간/);
  assert.doesNotMatch(modelFailure("untrusted provider error"), /untrusted|인용/);
});
const other = "log_" + "2".repeat(32);
const cursor = selection(first, "alerts", 1, 2, 2);
const page = { analysis_id: first, section: "alerts", number: 2, page: 2, event_ids: ["L1", "L2", "L3", "L4"] };

test("only a scoped reference can select the exact evidence position after reload", () => {
  const active = restoreLog(JSON.stringify(cursor));
  for (const [i, id] of page.event_ids.entries()) {
    const ref = { ...page, position: i + 1, event_id: id };
    assert.equal(citedPosition(active, page, ref), i + 1);
    for (const change of [{analysis_id: other}, {section: "deferred"}, {number: 1}, {page: 1}]) {
      assert.equal(citedPosition(active, page, {...ref, ...change}), null);
      assert.equal(citedPosition(active, {...page, ...change}, ref), null);
    }
    for (const change of [{event_id: "missing"}, {position: 0}, {position: 5}, {position: "1"}]) {
      assert.equal(citedPosition(active, page, {...ref, ...change}), null);
    }
    assert.equal(citedPosition({...active, id: other}, page, ref), null);
  }
});

test("late success or failure cannot follow an analyst to another finding", async () => {
  for (const reject of [false, true]) {
    const gate = latestRequest();
    const messages = [];
    const late = Promise.withResolvers();
    const firstTask = gate.run(() => late.promise, a => messages.push(a), () => messages.push("stale error"));
    gate.invalidate();
    const next = {...page, analysis_id: other};
    await gate.run(async () => next, a => messages.push(a), assert.fail);
    if (reject) late.reject(new Error("late"));
    else late.resolve(page);
    await firstTask;
    assert.deepEqual(messages, [next]);
    assert.equal(sameFinding(cursor, next), false);
  }
});

test("late reply cannot replace a newer reply in the same panel", async () => {
  const gate = latestRequest();
  const late = Promise.withResolvers();
  const messages = [];
  const old = gate.run(() => late.promise, a => messages.push(a), assert.fail);
  await gate.run(async () => "new", a => messages.push(a), assert.fail);
  late.resolve("old");
  await old;
  assert.deepEqual(messages, ["new"]);
});
