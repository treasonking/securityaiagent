const labels={plain:"기본",beginner:"쉬운 설명",detail:"상세 설명",expert:"전문가"};
export function requestText(text,level){
  if(!Object.hasOwn(labels,level))throw Error("설명 수준을 확인하세요.");
  return text.trim()+(level==="plain"?"":"\n"+labels[level]+"으로 답해줘.");
}

export function interval(range){
  return range?.length===2 ? range.map(x=>x.replace("T"," ")).join(" ~ ")+" 미만" : "";
}

export function deliveryLabel(a){
  if(a.delivery==="model"&&a.sentences?.length&&!a.sentences.some(s=>s.authored))
    return "GPT 근거 선택 · 서버가 구성한 답변";
  return ({model:"GPT 설명 완료",partial:"일부 설명 검증 실패 · 검증된 부분만 표시",
    server:"서버 관측 결과만 제공",api_error:"API 오류 · 서버 관측 결과만 제공",
    insufficient:"자료 부족",clarify:"추가 확인 필요"})[a.delivery]??"";
}

export function caveats(a){
  const visible=[a.text,...a.rows.flat()].join(" ");
  const limit=a.limitation&&!visible.includes(a.limitation)?a.limitation:"";
  const coverage=a.coverage&&!visible.includes(a.coverage)&&!limit.includes(a.coverage)?a.coverage:"";
  return {limit,coverage};
}

export function copyAnswer(a){
  const {limit,coverage}=caveats(a);
  return [deliveryLabel(a),a.period,interval(a.analysis_plan?.comparison_range)&&"비교 · "+interval(a.analysis_plan.comparison_range),
    a.text,...a.rows.map(r=>r.join(" · ")),...((a.incidents??[]).map(i=>i.label)),
    a.possible&&"가능한 원인 · "+a.possible,limit&&"한계 · "+limit,coverage&&"자료 범위 · "+coverage,a.recommendation].filter(Boolean).join("\n");
}

// Local file reader. New reviews are identified by a shared synthetic dataset
// and original question IDs, not by a display label or array position.
const sizes={quick:20,standard:50,full:150};
const finite=x=>Number.isFinite(x)&&x>=0;
const str=x=>typeof x==="string"&&x.length<6000;
export function parseTrial(data){
  const obj=JSON.parse(data);
  const v3=obj?.version===3;
  if(!(v3||obj?.version===2)||!["offline","double","live"].includes(obj.mode)||
    !(obj.model===null||str(obj.model))||!Array.isArray(obj.results)||
    obj.results.length>(v3?150:100)||(!v3&&!obj.results.length)||
    !obj.results.every(r=>r&&[r.id,r.question,r.text,r.status].every(str)&&r.id&&r.question&&
      // Optional local comparison material is never a delivered answer or a score.
      (r.review_server===undefined||(v3&&obj.mode==="live"&&!r.passed&&r.status==="failed"&&
        r.error==="UNVERIFIED_ANSWER"&&str(r.review_server)&&r.review_server.trim()))&&
      (r.review_draft===undefined||(v3&&obj.mode==="live"&&str(r.review_draft)&&r.review_draft.trim()&&
        !r.passed&&((r.status==="failed"&&r.error==="UNVERIFIED_ANSWER")||
                    (r.status==="done"&&r.delivery==="partial"))))&&
      (r.limitation==null||str(r.limitation))&&typeof r.passed==="boolean"&&
      Array.isArray(r.rows)&&r.rows.length<40&&r.rows.every(pair=>Array.isArray(pair)&&pair.length===2&&pair.every(str))&&
      (r.cost===null||finite(r.cost))&&finite(r.elapsed_ms)&&
      (r.usage===null||[r.usage?.requests,r.usage?.input_tokens,r.usage?.output_tokens].every(n=>Number.isSafeInteger(n)&&n>=0))&&
      r.checks&&typeof r.checks==="object"&&!Array.isArray(r.checks)&&Object.values(r.checks).every(v=>v===null||typeof v==="boolean"))||
    new Set(obj.results.map(r=>r.id)).size!==obj.results.length)throw Error("잘못된 평가 기록");
  if(v3&&(!Object.hasOwn(sizes,obj.size)||sizes[obj.size]!==obj.planned||
    !str(obj.dataset)||!/^[a-f0-9]{64}$/.test(obj.dataset)||obj.results.length>obj.planned||
    obj.processed!==obj.results.length||typeof obj.complete!=="boolean"||
    !(obj.stop_reason===null||str(obj.stop_reason))||
    obj.complete!==(obj.processed===obj.planned&&!obj.stop_reason&&obj.results.every(r=>r.status!=="failed"))||
    !obj.results.every(r=>["done","held","failed"].includes(r.status)&&
      ["intent","time","numeric","grounding","follow","form","claims","state"].every(k=>Object.hasOwn(r.checks,k))&&
      r.passed===!Object.values(r.checks).includes(false)&&(r.error==null||str(r.error))&&
      (r.hypothesis==null||str(r.hypothesis))&&["server",obj.mode].includes(r.author)&&
      (obj.mode!=="live"||r.usage!==null)&&str(r.category))))throw Error("평가 범위 또는 처리 건수 오류");
  return obj;
}

export function matchTrials(trials){
  const first=trials[0], questions=new Map();
  for(const trial of trials){
    if(first.dataset!==trial.dataset||first.size!==trial.size)throw Error("다른 평가 범위");
    for(const r of trial.results){
      if(questions.has(r.id)&&questions.get(r.id)!==r.question)throw Error("다른 질문");
      questions.set(r.id,r.question);
    }
  }
  return [...questions];
}

const mean=ns=>ns.length?ns.reduce((a,b)=>a+b,0)/ns.length:null;
const score=(v,limit)=>Math.max(0,1-v/limit);
export function quality(trial,reviews={}){
  const rows=trial.results, done=rows.filter(r=>r.status==="done");
  const times=rows.map(r=>r.elapsed_ms).sort((a,b)=>a-b), n=times.length;
  const counts={};
  for(const key of ["intent","time","numeric","grounding","follow","form","claims"]){
    const measured=rows.filter(r=>typeof r.checks[key]==="boolean"&&(key!=="claims"||r.status==="done"));
    counts[key]=[measured.filter(r=>r.checks[key]).length,measured.length];
  }
  const bodies=done.map(r=>(r.text||JSON.stringify(r.rows)).replace(/\s+/g," ").trim());
  const billed=rows.filter(r=>r.usage?.requests);
  const known=trial.mode==="live"&&billed.length>0&&billed.every(r=>r.cost!=null);
  const cost=known?billed.reduce((t,r)=>t+r.cost,0):null;
  const average=mean(times);
  const tokens=known?billed.reduce((t,r)=>t+r.usage.input_tokens+r.usage.output_tokens,0):null;
  const rated=done.filter(r=>reviews[r.id]?.rating&&reviews[r.id]?.claim);
  const flagged=rated.filter(r=>reviews[r.id].claim==="yes").length;
  const rates=Object.fromEntries(Object.entries(counts).map(([k,[ok,total]])=>[k,total?ok/total:null]));
  const userQuality=mean(rated.map(r=>(reviews[r.id].rating-1)/4));
  const total=trial.complete&&known&&rated.length===done.length&&rated.length>0&&
    done.every(r=>r.author==="live")&&["intent","time","numeric","grounding","follow"].every(k=>rates[k]!=null)
    ?20*rates.intent+25*(rates.numeric+rates.time+rates.grounding)/3+
     20*(1-flagged/rated.length)+15*rates.follow+10*userQuality+5*score(average,10000)+5*score(cost/n,.01):null;
  return {counts,average,tokens,cost,meanCost:known?cost/n:null,total,
    p50:n?(times[(n-1)>>1]+times[n>>1])/2:null,p95:n?times[Math.ceil(n*.95)-1]:null,
    duplicate:done.length?1-new Set(bodies).size/done.length:null,flagged,rated:rated.length,
    failed:rows.filter(r=>!r.passed).map(r=>r.id),
    misunderstood:rows.filter(r=>r.plan&&["intent","time","follow"].some(k=>r.checks[k]===false)).map(r=>r.id)};
}
