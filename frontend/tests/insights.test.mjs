import test from "node:test";
import assert from "node:assert/strict";
import {deliveryLabel,copyAnswer,interval,parseTrial,requestText} from "../src/insights.js";

test("source and fallback warnings survive copying without converting server observations to GPT answers",()=>{
  for(const [delivery,label] of Object.entries({model:"GPT 설명 완료",partial:"일부 설명 검증 실패",
    server:"서버 관측 결과만 제공",api_error:"API 오류",insufficient:"자료 부족",clarify:"추가 확인 필요"})){
    const observation={delivery,rows:[],text:"인증 실패 3건",limitation:"구간 한정"};
    assert.ok(deliveryLabel(observation).startsWith(label));
    assert.ok(copyAnswer(observation).startsWith(label));
    if(delivery!=="model")assert.doesNotMatch(copyAnswer(observation),/GPT 설명 완료/);
  }
});

test("identical coverage does not repeat or suppress distinct limits",()=>{
  const a={rows:[],text:"실패 3건",limitation:"일부 구간",coverage:"일부 구간"};
  assert.equal(copyAnswer(a),"실패 3건\n한계 · 일부 구간");
  assert.equal(copyAnswer({...a,text:"일부 구간"}),"일부 구간");
  assert.match(copyAnswer({...a,coverage:"수집 중단"}),/일부 구간\n자료 범위 · 수집 중단/);
});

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

test("sentence origin is explicit in the chat and clipboard, with legacy and partial labels preserved",()=>{
  const a={delivery:"model",text:"관측 로그 4건",rows:[],sentences:[{authored:false}]};
  assert.match(deliveryLabel(a),/GPT 근거 선택.*서버/);
  assert.ok(copyAnswer(a).startsWith(deliveryLabel(a)));
  assert.equal(deliveryLabel({...a,sentences:undefined}),"GPT 설명 완료");
  assert.equal(deliveryLabel({...a,sentences:[...a.sentences,{authored:true}]}),"GPT 설명 완료");
  assert.match(deliveryLabel({...a,delivery:"partial"}),/일부 설명/);
  assert.doesNotMatch(deliveryLabel({...a,delivery:"server"}),/GPT/);
});
