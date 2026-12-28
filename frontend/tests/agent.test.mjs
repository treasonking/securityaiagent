import test from "node:test";
import assert from "node:assert/strict";
import { active, replaceJob, memo } from "../src/agent.js";

test("plan, read and verification are cancellable, terminal states stop polling",()=>{
  for(const s of ["planning","reading","writing"])assert.equal(active(s),true);
  for(const s of ["held","failed","cancelled","done",undefined])assert.equal(active(s),false);
});
test("polls update the same job, bounded to eight results",()=>{
  let rows=[];
  for(let i=0;i<12;i++)rows=replaceJob(rows,{id:String(i)});
  assert.equal(rows.length,8);
  assert.equal(replaceJob(rows,{id:"11",saved:true}).length,8);
  assert.equal(replaceJob(rows,{id:"11",saved:true}).at(-1).saved,true);
});
test("developer memo includes verified observations without prompts, model text or source",()=>{
  const job={question:"secret",answer:"secret",path:"secret.py",steps:[{name:"compare_assessments",summary:"표본 부족"}]};
  assert.throws(()=>memo({...job,status:"failed"}));
  const text=memo({...job,status:"held"});
  assert.match(text,/판정 보류/);
  assert.match(text,/표본 부족/);
  assert.doesNotMatch(text,/secret/);
});
