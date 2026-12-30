import test from "node:test";
import assert from "node:assert/strict";
import {copyAnswer,interval,parseTrial,requestText} from "../src/insights.js";

test("answer clipboard includes limits, applied period and ordered evidence, not private prompt",()=>{
  const copied=copyAnswer({question:"private",period:"오늘",text:"",rows:[["실패","없음"]],limitation:"자료 한정",
    incidents:[{label:"사건 가"}],analysis_plan:{comparison_range:["어제","오늘"]}});
  assert.equal(copied,"오늘\n비교 · 어제 ~ 오늘 미만\n실패 · 없음\n사건 가\n한계 · 자료 한정");
  assert.equal(interval([]),"");
});
test("style is explicit and the original question remains intact",()=>{
  assert.equal(requestText("오늘 24건","plain"),"오늘 24건");
  assert.match(requestText("오늘 24건","beginner"),/^오늘 24건\n쉬운/);
  assert.throws(()=>requestText("q","bad"));
});
test("human review reads local trial files, rejects malformed data and duplicate rows",()=>{
  const row={id:"사건-01",question:"오늘",text:"관측",status:"done",passed:true,elapsed_ms:0,cost:null,usage:null,checks:{time:true},rows:[]};
  const data={version:2,mode:"double",model:"sdk-double",results:[row]};
  assert.deepEqual(parseTrial(JSON.stringify(data)),data);
  for(const change of [{mode:"unknown"},{version:1},{results:[row,row]},{results:[{...row,text:{}}]}])
    assert.throws(()=>parseTrial(JSON.stringify({...data,...change})));
});
