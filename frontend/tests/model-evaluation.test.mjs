import test from "node:test";
import assert from "node:assert/strict";
import {matchTrials,parseTrial,quality} from "../src/insights.js";

const checks={time:true,numeric:true,follow:null,form:true,intent:true,grounding:true,claims:true,state:true};
const row={id:"v2/기간-01",question:"오늘",text:"관측",rows:[],category:"기간",status:"done",error:null,plan:{},
  author:"live",elapsed_ms:250,cost:.001,usage:{requests:1,input_tokens:4,output_tokens:2},passed:true,checks};
const other={...row,id:"v2/기간-02",question:"어제",elapsed_ms:750,checks:{...checks,follow:true}};
const trial={version:3,planned:20,processed:2,size:"quick",dataset:"a".repeat(64),complete:false,stop_reason:"CANCELLED",
  mode:"live",model:"test",results:[row,other]};
const parse=t=>parseTrial(JSON.stringify(t));
test("incomplete and zero-result imports cannot masquerade as full evaluations",()=>{
  assert.deepEqual(parse(trial),trial);
  const zero=parse({...trial,processed:0,results:[]});
  assert.equal(quality(zero).average,null);
  for(const fields of [{complete:true},{size:"full"},{results:[row,row]},
    {results:[row,{...other,error:{}}]}, {results:[row,{...other,cost:-1}]}])
    assert.throws(()=>parse({...trial,...fields}));
});
test("compare matching questions only, with missing rows left missing",()=>{
  const subset=parse({...trial,processed:1,results:[other]});
  assert.equal(matchTrials([subset,trial]).length,2);
  assert.throws(()=>matchTrials([trial,{...trial,dataset:"b".repeat(64)}]));
  assert.throws(()=>matchTrials([subset,{...subset,results:[{...other,question:"다른 질문"}]}]));
});
test("visible summary computes measured denominators, duplicates, speed and costs",()=>{
  const result=quality(trial);
  assert.deepEqual(result.counts.follow,[1,1]);
  assert.equal(result.average,500);
  assert.equal(result.p50,500);
  assert.equal(result.p95,750);
  assert.equal(result.tokens,12);
  assert.equal(result.meanCost,.001);
  assert.equal(result.duplicate,.5);
  assert.equal(result.total,null);
  const failed={...row,passed:false,cost:null,status:"failed",checks:{...checks,intent:false}};
  const issues=quality({...trial,results:[failed,other]});
  assert.deepEqual(issues.failed,[row.id]);
  assert.deepEqual(issues.misunderstood,[row.id]);
  assert.equal(issues.cost,null);
});
test("no automatic language credit or synthetic score, even on complete trials",()=>{
  const rows=Array.from({length:20},(_,i)=>({...other,id:"v2/기간-"+i}));
  const full=parse({...trial,processed:20,complete:true,stop_reason:null,results:rows});
  const reviews=Object.fromEntries(rows.map(r=>[r.id,{rating:5,claim:"no"}]));
  assert.equal(quality(full).total,null);
  assert.equal(quality({...full,mode:"double"},reviews).total,null);
  assert.equal(quality(full,reviews).total,99.125);
  reviews[rows[0].id]={rating:1,claim:"yes"};
  assert.equal(quality(full,reviews).total,97.625);
  assert.equal(quality({...full,results:rows.map(r=>({...r,checks}))},reviews).total,null);
});

test("local rejected drafts never become delivered text or earn credit",()=>{
  const failed={...row,text:"",error:"UNVERIFIED_ANSWER",status:"failed",passed:false,author:"server",
    checks:{...checks,state:false}};
  const material={review_draft:"검토 전용 원문",review_server:"관측 로그 4건"};
  const base={...trial,results:[failed,other]};
  const load=(r,mode="live")=>parse({...trial,mode,results:[r,other]});
  const inspected=load({...failed,...material});
  assert.equal(inspected.results[0].text,"");
  assert.deepEqual(quality(inspected),quality(base));
  assert.equal(quality(inspected).total,null);
  const partial=load({...failed,status:"done",error:null,delivery:"partial",review_draft:"검토용"});
  assert.equal(partial.results[0].passed,false);
  assert.throws(()=>load({...failed,...material},"offline"));
  assert.throws(()=>load({...row,review_draft:"원문"}));
  assert.throws(()=>load({...row,review_server:"대체"}));
  assert.throws(()=>load({...failed,review_draft:{}}));
  assert.throws(()=>load({...failed,review_draft:"x".repeat(6000)}));
});
