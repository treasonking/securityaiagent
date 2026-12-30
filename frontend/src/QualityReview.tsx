import {useEffect,useState} from "react";
import {api} from "./ControlCenter";
import {parseTrial,type Trial,type Usage} from "./insights.js";

export function Statistics({job}:{job:Usage}){
  const {metrics:m,usage:u}=job;
  return <small>{m.model||"오프라인"} · {m.elapsed_ms} ms · 호출 {u.requests}회
    {!!u.requests&&<> · 입력 {u.input_tokens||"미집계"} / 출력 {u.output_tokens||"미집계"} / 전체 {m.total_tokens||"미집계"} 토큰
      {m.estimated_usd!=null?" · 예상 $"+m.estimated_usd.toFixed(7)+" ("+m.price_date+")":" · 비용 미산출"}</>}
    {job.error&&" · "+job.error}</small>;
}

export default function QualityReview(){
  const [usage,show]=useState<Usage[]>();
  const [trials,set]=useState<Trial[]>([]);
  const [id,choose]=useState("");
  const [issue,warn]=useState("");
  const [notes,edit]=useState<Record<string,string>>({});
  useEffect(()=>{void api<Usage[]>("agent/usage").then(show).catch(()=>warn("사용량을 조회할 수 없습니다."));},[]);
  async function read(files:FileList|null){
    if(!files?.length)return;
    try{
      if(files.length>3)throw Error();
      const data=await Promise.all(Array.from(files,async f=>{
        if(f.size>2000000)throw Error();
        return parseTrial(await f.text());
      }));
      set(data);choose(data[0].results[0].id);warn("");edit({});
    }catch{warn("V2 또는 RC1 평가 JSON을 1~3개 선택하세요. 파일당 최대 2 MB입니다.");}
  }
  const example=trials[0]?.results.find(r=>r.id===id);
  function download(){
    const url=URL.createObjectURL(new Blob([JSON.stringify({profiles:trials.map(r=>[r.mode,r.model]),notes},null,2)],{type:"application/json"}));
    const a=document.createElement("a");a.href=url;a.download="quality-notes.json";a.click();
    setTimeout(()=>URL.revokeObjectURL(url),500);
  }
  return <>
    <details><summary>현재 세션 조사 사용량 · 최근 {usage?.length??0}건</summary>
      {usage?.map((job,i)=><p key={i}><Statistics job={job}/></p>)}
      <small>입력 전체에 일반 단가를 적용한 추정치입니다. 캐시 할인과 요금제는 반영하지 않습니다.</small></details>
    <h3>한국어 답변 비교 · V2 / RC1</h3>
    <label>평가 JSON 열기 (최대 3개)<input type="file" multiple accept=".json" onChange={e=>void read(e.target.files)}/></label>
    <small>파일은 이 화면에서만 읽습니다. 다른 파일을 열거나 화면을 떠나기 전에 검토 메모를 내려받으세요.</small>
    {issue&&<p role="alert">{issue}</p>}
    {example&&<><select value={id} aria-label="비교 문항" className="v2-question" onChange={e=>choose(e.target.value)}>
      {trials[0].results.map(r=><option key={r.id} value={r.id}>{r.id} · {r.question}</option>)}</select>
      <div className="v2-trials">{trials.map((t,i)=>{
        const r=t.results.find(row=>row.id===id&&row.question===example.question);
        return <article className="lab-trial" key={i}><b>{{offline:"오프라인",double:"SDK 대역",live:"실제 모델"}[t.mode]} {t.model} · {t.results.filter(row=>row.passed).length}/{t.results.length}</b>
          {!r?<p>같은 문항이 없습니다.</p>:<>
            <p className="agent-answer">{r.text||r.rows.map(pair=>pair.join(" · ")).join("\n")||r.status}</p>
            <small>{r.limitation} · {r.elapsed_ms} ms {r.usage&&" · "+(r.usage.input_tokens+r.usage.output_tokens)+" 토큰"} {r.cost!=null&&" · $"+r.cost}</small>
            <details><summary>{r.passed?"구조 검사 통과":"검토 필요"} · 기대와 관측</summary>
              <pre>{JSON.stringify({expected:r.expected,plan:r.plan,observations:r.observations,checks:r.checks},null,2)}</pre></details>
          </>}</article>;
      })}</div>
      <label>자연스러움과 설명 품질
        <textarea className="v2-question" value={notes[id]??""} maxLength={800}
          onChange={e=>edit({...notes,[id]:e.target.value})}/></label>
      <button onClick={download}>검토 메모 내려받기</button></>}
  </>;
}
