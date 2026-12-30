const labels={plain:"기본",beginner:"쉬운 설명",detail:"상세 설명",expert:"전문가"};
export function requestText(text,level){
  if(!Object.hasOwn(labels,level))throw Error("설명 수준을 확인하세요.");
  return text.trim()+(level==="plain"?"":"\n"+labels[level]+"으로 답해줘.");
}

export function interval(range){
  return range?.length===2 ? range.map(x=>x.replace("T"," ")).join(" ~ ")+" 미만" : "";
}

export function copyAnswer(a){
  return [a.period,interval(a.analysis_plan?.comparison_range)&&"비교 · "+interval(a.analysis_plan.comparison_range),
    a.text,...a.rows.map(r=>r.join(" · ")),...((a.incidents??[]).map(i=>i.label)),
    a.possible&&"가능한 원인 · "+a.possible,"한계 · "+a.limitation,a.recommendation].filter(Boolean).join("\n");
}

// The benchmark reader has no API access. Reject unexpected values before rendering.
export function parseTrial(data){
  const obj=JSON.parse(data);
  const str=x=>typeof x==="string"&&x.length<6000;
  if(obj?.version!==2||!["offline","double","live"].includes(obj.mode)||
    !(obj.model===null||str(obj.model))||!Array.isArray(obj.results)||!obj.results.length||obj.results.length>100||
    !obj.results.every(r=>r&&[r.id,r.question,r.text,r.status].every(str)&&
      (r.limitation==null||str(r.limitation))&&typeof r.passed==="boolean"&&
      Array.isArray(r.rows)&&r.rows.length<40&&r.rows.every(pair=>Array.isArray(pair)&&pair.length===2&&pair.every(str))&&
      (r.cost===null||Number.isFinite(r.cost))&&Number.isFinite(r.elapsed_ms)&&
      (r.usage===null||[r.usage?.requests,r.usage?.input_tokens,r.usage?.output_tokens].every(Number.isSafeInteger))&&
      r.checks&&Object.values(r.checks).every(v=>v===null||typeof v==="boolean"))||
    new Set(obj.results.map(r=>r.id)).size!==obj.results.length)throw Error("잘못된 평가 기록");
  return obj;
}
