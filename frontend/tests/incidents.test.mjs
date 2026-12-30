import test from "node:test";
import assert from "node:assert/strict";
import { states, levels, reportWindow, periods, orderedTimeline } from "../src/network/period.js";
import { restoreTab } from "../src/network/net.js";

test("incident links reopen the incident tab with all six lifecycle states",()=>{
  assert.equal(restoreTab("cases"),"cases");
  assert.deepEqual(Object.values(states),["신규","검토 중","확인 필요","정상 활동","해결 완료","판단 보류"]);
  assert.deepEqual(Object.keys(levels),["high","medium","low"]);
});
test("dashboard sends only the chosen range and nature, never an incidental case or override",()=>{
  for (const period of Object.keys(periods).filter(k=>k!=="custom")){
    assert.deepEqual(reportWindow({period,nature:"synthetic",case_id:"elsewhere",start:11},[]),{period,nature:"synthetic"});
  }
  for(const bad of ["case","constructor","invalid"]) assert.equal(reportWindow({period:bad,nature:"actual"},[]),null);
  assert.equal(reportWindow({period:"week",nature:"mixed"},[]),null);
});
test("custom analysis and reports share the same local half-open interval",()=>{
  const window={period:"custom",nature:"actual"};
  const start="2026-01-01T12:05";
  for(const end of ["",start,"2025-01-01T00:00","2026-06-01T12:05"])
    assert.equal(reportWindow(window,[start,end]),null);
  const result=reportWindow(window,[start,"2026-01-02T12:05"]);
  assert.equal(result.start,new Date(2026,0,1,12,5).getTime()/1000);
  assert.equal(result.end-result.start,86400);
});
test("merge logs and alert references without confusing event ID with an alert",()=>{
  const events=[{id:6,at:3,label:"login"},{id:7,at:7,label:"login"}];
  const alerts=[{id:"alr",last_at:5,title:"notice"}];
  const merged=orderedTimeline(events,alerts);
  assert.deepEqual(merged.map(x=>[x.at,x.id]),[[3,6],[5,"alr"],[7,7]]);
  assert.equal(events.length,2);
});
