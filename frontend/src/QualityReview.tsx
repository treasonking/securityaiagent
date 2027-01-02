import {useEffect,useState,useRef} from "react";
import {api} from "./ControlCenter";
import {parseTrial,matchTrials,quality,type Rating,type Review,type Trial,type Usage} from "./insights.js";

export function modelLabel(job:Usage){
  return job.metrics.model || (job.method==="openai" ? "OpenAI 선택" : "오프라인");
}

export function Statistics({job}:{job:Usage}){
  const {metrics:m,usage:u}=job;
  return <small>{modelLabel(job)} · {m.elapsed_ms} ms · 호출 {u.requests}회
    {!!u.requests&&<> · 입력 {u.input_tokens||"미집계"} / 출력 {u.output_tokens||"미집계"} / 전체 {m.total_tokens||"미집계"} 토큰
      {m.estimated_usd!=null?" · 예상 $"+m.estimated_usd.toFixed(7)+" ("+m.price_date+")":" · 비용 미산출"}</>}
    {job.error&&" · "+job.error}</small>;
}

const labels={intent:"질문 의도",time:"날짜·기간",numeric:"수치",grounding:"관측 근거",follow:"후속 문맥",form:"형식·요청 난이도"};
const modes={offline:"오프라인",double:"SDK 대역",live:"실제 모델"};
const fmt=(n:number|null,digits=1)=>n==null?"미측정":n.toFixed(digits);
const pct=(n:number,d:number)=>d?(n*100/d).toFixed(1)+"% ("+n+"/"+d+")":"미측정";
const price=(n:number|null)=>n==null?"미측정":"$"+fmt(n,7);
const letter=(index:number)=>"ABC"[index];

function TrialSummary({trial,review,open}:{trial:Trial;review:Review;open:(id:string)=>void}){
  const s=quality(trial,review);
  const [safe,screened]=s.counts.claims;
  return <>
    <p>처리 {trial.results.length} / {trial.planned??"규모 미기록"} · 답변 {trial.results.filter(r=>r.status==="done").length}
      {" · 보류 "}{trial.results.filter(r=>r.status==="held").length} · 구조 통과 {trial.results.filter(r=>r.passed).length}</p>
    {trial.complete===false&&<p role="alert">미완료 · {trial.stop_reason||"중단"}</p>}
    <dl>{Object.entries(labels).map(([k,v])=><div key={k}><dt>{v}</dt><dd>{pct(...s.counts[k])}</dd></div>)}
      <div><dt>답변 중복</dt><dd>{s.duplicate==null?"미측정":fmt(s.duplicate*100)+"%"}</dd></div>
      <div><dt>확정 표현 등 자동 경고</dt><dd>{pct(screened-safe,screened)}</dd></div>
      <div><dt>사람이 확인한 무근거 주장</dt><dd>{pct(s.flagged,s.rated)}</dd></div>
      <div><dt>평균 / P50 / P95 (ms)</dt><dd>{[s.average,s.p50,s.p95].map(n=>fmt(n)).join(" / ")}</dd></div>
      <div><dt>전체 토큰</dt><dd>{s.tokens??"미측정"}</dd></div>
      <div><dt>전체 / 문항당 예상 비용</dt><dd>{price(s.cost)} / {price(s.meanCost)}</dd></div>
      <div><dt>종합 점수</dt><dd>{s.total==null?"산출 보류":fmt(s.total)+" / 100"}</dd></div>
    </dl>
    <small>실제 생성 답변을 모두 검토하고 비용·시간·정확도 측정이 있어야 종합 점수가 나옵니다.</small>
    {([["실패 문항",s.failed],["의도·기간·문맥 오해",s.misunderstood]] as const).map(([title,list])=>
      <details key={title}><summary>{title} {list.length}건</summary>
        <div className="lab-options">{list.map(id=><button key={id} onClick={()=>open(id)}>{id}</button>)}</div></details>)}
  </>;
}

export default function QualityReview(){
  const [usage,show]=useState<Usage[]>();
  const [trials,set]=useState<Trial[]>([]);
  const [questions,list]=useState<[string,string][]>([]);
  const [id,choose]=useState("");
  const [issue,warn]=useState("");
  const [notes,edit]=useState<Record<string,string>>({});
  const [reviews,rate]=useState<Review[]>([]);
  const [votes,vote]=useState<Record<string,string>>({});
  const [draftVotes,setDraftVotes]=useState<Record<string,string>>({});
  const [blind,hide]=useState(true);
  const [drafts,showDrafts]=useState(false);
  const pending=useRef(0);
  useEffect(()=>{void api<Usage[]>("agent/usage").then(show).catch(()=>warn("사용량을 조회할 수 없습니다."));},[]);
  async function read(files:FileList|null){
    if(!files?.length)return;
    const request=++pending.current;
    try{
      if(files.length>3)throw Error();
      const data=await Promise.all(Array.from(files,async f=>{
        if(f.size>2000000)throw Error();
        return parseTrial(await f.text());
      }));
      if(request!==pending.current)return;
      const pairs=matchTrials(data);
      // Assign letters once per import. Revealing the identities never moves ratings.
      for(let i=data.length-1;i>0;--i){
        const j=crypto.getRandomValues(new Uint32Array(1))[0]%(i+1);
        [data[i],data[j]]=[data[j],data[i]];
      }
      set(data);list(pairs);choose(pairs[0]?.[0]??"");warn("");edit({});vote({});setDraftVotes({});rate(data.map(()=>({})));hide(data.length>1);showDrafts(false);
    }catch{
      if(request===pending.current)warn("새 파일을 적용하지 않았습니다. 같은 규모·자료의 평가 JSON을 선택하세요 (1~3개, 각각 최대 2 MB).");
    }
  }
  function saveRating(i:number,change:Rating){
    rate(old=>old.map((all,j)=>i===j?{...all,[id]:{...all[id],...change}}:all));
  }
  function download(){
    const profiles=trials.map((t,i)=>({letter:letter(i),mode:t.mode,model:t.model,size:t.size,dataset:t.dataset,
      review:reviews[i],summary:quality(t,reviews[i])}));
    const url=URL.createObjectURL(new Blob([JSON.stringify({profiles,notes,votes,draftVotes},null,2)],{type:"application/json"}));
    const a=document.createElement("a");a.href=url;a.download="quality-notes.json";a.click();
    setTimeout(()=>URL.revokeObjectURL(url),500);
  }
  const rows=trials.map(t=>t.results.find(r=>r.id===id));
  const canInspect=trials.some(t=>t.results.some(r=>r.review_draft));
  const inspecting=drafts&&rows.some(r=>r?.review_draft);
  const choices=inspecting?draftVotes:votes;
  const selectVote=inspecting?setDraftVotes:vote;
  return <>
    <details><summary>현재 세션 조사 사용량 · 최근 {usage?.length??0}건</summary>
      {usage?.map((job,i)=><p key={i}><Statistics job={job}/></p>)}
      <small>입력 전체에 일반 단가를 적용한 추정치입니다. 캐시 할인과 요금제는 반영하지 않습니다.</small></details>
    <h2>한국어 답변 비교</h2>
    <p>같은 평가의 <code>*-review.json</code>을 함께 여세요. 기존 V2·RC1 파일도 읽을 수 있습니다.</p>
    <div className="review-actions">
      <label>평가 JSON 열기 (최대 3개)<input type="file" multiple accept=".json" onChange={e=>{void read(e.target.files);e.target.value=""}}/></label>
      {trials.length>0&&<label><input type="checkbox" checked={blind} onChange={e=>hide(e.target.checked)}/> 블라인드 평가</label>}
      {canInspect&&<label><input type="checkbox" checked={drafts} onChange={e=>showDrafts(e.target.checked)}/> 검토용 초안 비교</label>}
    </div>
    {drafts&&<p role="alert">{inspecting?"두 답변을 검토용으로 표시합니다. 검증에 실패한 원문이 포함되어 있으므로 사실로 인용하지 마세요.":"이 문항은 별도 초안이 없어 제품 결과를 표시합니다."}</p>}
    <small>파일은 이 화면에만 남습니다. 다른 파일을 열거나 이동하기 전에 메모를 내려받으세요.</small>
    {issue&&<p role="alert">{issue}</p>}
    {!!trials.length&&<>
      <p><strong>{trials[0].size?.toUpperCase()??"이전 형식"}</strong> · {Array.from(new Set(trials.map(t=>modes[t.mode]))).sort().join(" / ")}
        {trials.some(t=>t.mode!=="live")&&" · 로컬 측정은 실모델 성능이 아닙니다."}</p>
      {blind?<p>답변 순서를 섞었습니다. 모델명과 비용·집계는 블라인드를 해제하면 표시됩니다.</p>:
        <div className="v2-trials">{trials.map((t,i)=><article key={i} className="lab-trial">
          <b>{letter(i)} · {modes[t.mode]} {t.model}</b>
          <TrialSummary trial={t} review={reviews[i]} open={choose}/>
        </article>)}</div>}
      {trials.some(t=>t.complete===false)&&<p role="alert">완료하지 못한 평가가 포함되어 있습니다. 실패하거나 보류된 답변을 검증 성공으로 집계하지 않습니다.</p>}
      {!!questions.length&&<>
        <select value={id} aria-label="비교 문항" className="v2-question" onChange={e=>choose(e.target.value)}>
          {questions.map(([key,q])=><option key={key} value={key}>{key} · {q}</option>)}</select>
        <div className="v2-trials">{rows.map((r,i)=>{
          const t=trials[i], current=reviews[i][id]??{};
          return <article className="lab-trial" key={i}><b>답변 {letter(i)} {!blind&&[modes[t.mode],t.model].join(" ")}</b>
            {!r?<p>이 문항은 실행되지 않았습니다.</p>:<>
              <p className="agent-answer">{(inspecting&&r.review_draft)||r.review_server||r.text||r.rows.map(pair=>pair.join(" · ")).join("\n")||r.error||r.status}</p>
              {!inspecting&&r.hypothesis&&<p>확인되지 않은 해석 · {r.hypothesis}</p>}
              <small>
                {!inspecting&&(r.status==="held"?"판정 보류 · ":r.review_server?"검증 실패 · 서버 관측 결과만 제공 ":r.status==="failed"?"실패 · ":r.delivery==="partial"?"일부 설명 검증 실패 · ":"")}
                {(!inspecting||!r.review_draft)&&r.limitation}
                {!blind&&<> · {r.elapsed_ms} ms {r.usage&&" · "+(r.usage.input_tokens+r.usage.output_tokens)+" 토큰"} {r.cost!=null&&" · "+price(r.cost)}</>}
              </small>
              <details><summary>{!blind&&(r.passed?"구조 검사 통과 · ":"검토 필요 · ")}근거와 관측값</summary>
                <pre>{JSON.stringify(blind&&inspecting?{근거:r.evidence?.refs,안내:"블라인드를 해제하면 전체 관측값과 채점을 볼 수 있습니다."}:
                  {관측값:r.observations,근거:r.evidence,계획:r.plan,기대:r.expected,채점:r.checks,경고:r.warnings},null,2)}</pre></details>
              {!inspecting&&r.status==="done"&&<>
                <label>자연스러움과 요청 난이도
                  <select className="v2-question" value={current.rating??""} onChange={e=>saveRating(i,{rating:Number(e.target.value)||undefined})}>
                    <option value="">평가 전</option>{[1,2,3,4,5].map((n,j)=><option key={n} value={n}>{n} · {["매우 부족","부족","보통","좋음","매우 좋음"][j]}</option>)}</select></label>
                <label>근거가 없는 주장이 있나요?
                  <select className="v2-question" value={current.claim??""} onChange={e=>saveRating(i,{claim:e.target.value as Rating["claim"]})}>
                    <option value="">검토 전</option><option value="no">없음</option><option value="yes">있음</option></select></label>
              </>}
            </>}</article>;
        })}</div>
        {rows.length>1&&rows.every(Boolean)&&<label>{inspecting?"검토용 초안 선호":"선호하는 답변"}
          <select className="v2-question" value={choices[id]??""} onChange={e=>selectVote({...choices,[id]:e.target.value})}>
            <option value="">선택 전</option>{rows.map((_,i)=><option key={i}>{letter(i)}</option>)}<option>동점</option><option>판단 보류</option></select></label>}
        <label>검토 메모<textarea className="v2-question" value={notes[id]??""} maxLength={800}
          onChange={e=>edit({...notes,[id]:e.target.value})}/></label>
      </>}
      <button disabled={blind} onClick={download}>검토 메모 내려받기</button>
      <small> 블라인드를 해제하면 모델명과 선호도, 문항별 검토를 함께 저장합니다.</small>
    </>}
  </>;
}
