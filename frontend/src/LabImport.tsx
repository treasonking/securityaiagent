import {useEffect,useState} from "react";
import {readBatch} from "./lab.js";
import {investigationRequest} from "./api";

type Row={index:number;status:string;run?:string;kind?:string;count?:number;verdict?:string;original?:string;state?:string};
type Result={rows:Row[];ready:number;allowed:boolean;digest:string;imported?:number};
type Entry={resource:string;created_at:string;batch:string};
const labels:Record<string,string>={ready:"준비됨",duplicate:"기존 기록 유지",conflict:"이전 자료와 충돌",
  repeated:"묶음 내 중복",missing_evidence:"증거 누락",missing_report:"보고서 누락",missing_contract:"계약 누락",
  verification_failed:"재판정 또는 형식 불일치",invalid:"지원하지 않는 형식 또는 민감정보",imported:"가져옴"};

export default function LabImport({reload,open}:{reload:()=>void;open:(key:string)=>void}){
  const [files,select]=useState<File[]>([]);
  const [preview,set]=useState<Result>();
  const [history,show]=useState<Entry[]>([]);
  const [busy,lock]=useState(false);
  const [message,notify]=useState("");
  const path="/assistant/imports";
  useEffect(()=>{void investigationRequest<Entry[]>(path).then(show).catch(()=>notify("이력 조회 실패"));},[preview?.imported]);
  function choose(value:FileList|null){select(Array.from(value||[]));set(undefined);notify("");}
  async function submit(commit:boolean){
    lock(true);notify("");
    try{
      const batch=await readBatch(files);
      const result=await investigationRequest<Result>(path+(commit?"/commit":"/preview"),
        {batch,digest:commit?preview?.digest:undefined});
      set(result);
      if(commit){reload();notify(result.imported+"건을 저장했습니다.");}
    }catch(e){
      set(undefined);
      notify(commit?"파일 또는 이력이 바뀌었거나 저장에 실패했습니다. 이력을 확인하고 다시 선택하세요.":
        e instanceof SyntaxError?"JSON 형식을 확인하세요.":e instanceof Error?e.message:"자료를 확인하세요.");
    }finally{lock(false);}
  }
  return <details className="ws-card lab-inbox"><summary>실습 자료 가져오기　·　최근 이력 {history.length}건</summary>
    <p>로컬 또는 공유 폴더에서 정제한 실행 결과와 방어 로그만 선택하세요. 파일 이름과 경로는 서버로 보내지 않습니다.</p>
    <div className="lab-files">
      <label>실행 폴더<input type="file" multiple disabled={busy} ref={e=>e?.setAttribute("webkitdirectory","")}
        onChange={e=>choose(e.target.files)}/></label>
      <label>개별 파일<input type="file" multiple accept=".json,.jsonl" disabled={busy}
        onChange={e=>choose(e.target.files)}/></label>
    </div>
    <small>report · evidence · verification_contract · replay · reproduction JSON / 정제 JSONL. 최대 64건, 10 MiB. 인증정보가 있는 폴더는 제외하세요.</small>
    <div className="ws-line"><button disabled={!files.length||busy} onClick={()=>void submit(false)}>가져오기 미리보기</button>
      {preview?.allowed&&<button className="ws-primary" disabled={busy} onClick={()=>void submit(true)}>
        확인한 {preview.ready}건 저장</button>}</div>
    {busy&&<p role="status">자료를 검증하고 있습니다…</p>}
    {message&&<p role="status">{message}</p>}
    {preview&&<div className="ws-scroll">{preview.rows.map(r=><p key={r.index}>
      <b>{r.run?.slice(-8)||"자료 "+(r.index+1)} · {labels[r.status]}</b> {r.count!==undefined&&
        (r.kind==="log"?"로그 행 ":"근거 ")+r.count} {r.original&&r.original+" → "+r.verdict}
      {r.state==="withheld"&&" · 계약 없음, 독립 검증 보류"}</p>)}</div>}
    {preview&&!preview.allowed&&!preview.imported&&<p>저장할 수 있는 새 묶음이 없습니다. 중복은 건너뛰고 오류가 있으면 전체 저장을 중지합니다.</p>}
    {!!history.length&&<details><summary>이전 가져오기 열기</summary><div className="ws-scroll">
      {history.map(h=><button className="ws-row" key={h.resource} onClick={()=>open(h.resource)}>
        {h.created_at.slice(0,16)} · {h.batch.slice(0,5)} · {h.resource.startsWith("log_")?"로그":"평가"} {h.resource.slice(-8)} ↗</button>)}
    </div></details>}
  </details>;
}
