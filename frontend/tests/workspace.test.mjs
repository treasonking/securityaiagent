import test from "node:test";
import assert from "node:assert/strict";
import { filtered, selectionKey, restoreRuns } from "../src/workspace.js";
import { promptCommand } from "../src/investigation.js";
const id="run_"+"a".repeat(32);
test("all six filters compose on a UTC date",()=>{
  const full={scenario:"s",target:"t",provider:"mock",verdict:"VULNERABLE",transport:"function",date:"2026-10-15"};
  const row={...full,started:"2026-10-15T21:22:23Z"};
  const data=[row,...Object.keys(full).map(k=>({...row,[k==="date"?"started":k]:"different"}))];
  assert.deepEqual(filtered(data,full),[row]);
  assert.deepEqual(filtered(data,{provider:""}),data);
});
test("saved selection rejects paths and duplicate runs",()=>{
  assert.deepEqual(restoreRuns(JSON.stringify([id])),[id]);
  for (const ids of [[id,id],["../secrets"],["bad"],null]) assert.deepEqual(restoreRuns(JSON.stringify(ids)),[]);
});
test("assistant commands preserve the reviewed workspace scope and only its coordinates",()=>{
  const scope=selectionKey([id],{id:"log_test",number:3,section:"alerts"},["begin","end"]);
  assert.deepEqual(promptCommand(scope,"rev","records","질문").scope,scope);
  assert.equal(scope.number,3);
  assert.equal(selectionKey([],null,[]).start,null);
});
