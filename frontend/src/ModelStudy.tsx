import {useState} from "react";
import {useAssistant} from "./Assistant";

type Trial={model:string;mode:"live"|"double"|"replay";group:"original"|"independent";
  metrics:Record<string,number|null>;results:{tokens?:{input_tokens:number;output_tokens:number};estimated_usd?:number}[]};
const metrics={request_success:"요청 성공",completion:"작업 완료",citation_accuracy:"필수 근거 인용",required_read_rate:"자료 조회",format_rate:"형식 충족"};
const modes={live:"실모델",double:"SDK 대역",replay:"이전 응답 재생"};

export default function ModelStudy(){
  const {mode,selecting,selectModel,discover,preferred,prefer}=useAssistant();
  const [groups,set]=useState<Trial[]>([]);
  const [issue,warn]=useState("");
  async function read(file?:File){
    if(!file)return;
    try{
      if(file.size>1000000)throw Error();
      const rows:Trial[]=JSON.parse(await file.text()).groups;
      if(!Array.isArray(rows)||!rows.length||rows.length>40||!rows.every(g=>typeof g.model==="string"&&
        Object.hasOwn(modes,g.mode)&&["original","independent"].includes(g.group)&&
        g.metrics&&Object.values(g.metrics).every(v=>v===null||Number.isFinite(v))&&
        Array.isArray(g.results)&&g.results.every(r=>r&&(!r.tokens||
          [r.tokens.input_tokens,r.tokens.output_tokens,r.estimated_usd].every(Number.isFinite)))))throw Error();
      set(rows);warn("");
    }catch{set([]);warn("모델 비교 명령으로 만든 JSON 파일을 확인하세요.");}
  }
  return <>
    <div className="lab-options">
      {mode?.configured.map(name=><button key={name} aria-pressed={mode.model===name&&mode.method==="openai"}
        disabled={selecting||!mode.available.includes(name)} onClick={()=>selectModel(name)}>
        {name} · {mode.available.includes(name)?"선택 가능":mode.checked?"사용 불가":"미확인"}</button>)}
    </div>
    <button onClick={discover} disabled={!mode?.can_check||selecting}>계정의 모델 목록 확인</button>
    <p>목록 조회는 OpenAI에 계정 권한만 확인합니다. 모델을 선택하면 질문마다 외부 전송과 비용이 발생할 수 있습니다.</p>
    <p>현재 선택 · {mode?.method==="openai"?mode.model:"오프라인"}</p>
    <h3>이 브라우저의 기본 모델</h3>
    <p>저장한 선택 · {mode?.configured.includes(preferred)?preferred:"서버 기본값"} · 새 로그인은 오프라인으로 시작합니다.</p>
    <div className="lab-options">{mode?.available.map(name=>
      <button key={name} disabled={selecting||mode.method!=="records"} onClick={()=>prefer(name)}
        aria-pressed={preferred===name}>{name} 기본값 저장</button>)}
      {preferred&&<button disabled={selecting} onClick={()=>prefer("")}>기억한 선택 지우기</button>}</div>
    <small>오프라인에서 계정 목록을 확인한 뒤 저장하세요. 설정 변경 시 현재 대화가 초기화될 수 있습니다.
      다음 로그인에서도 목록 확인 후 적용하며, OpenAI 전송은 직접 켜야 합니다.</small>
    <details><summary>기존 에이전트 평가 파일</summary>
    <h3>모델 비교 기록</h3>
    <label>비교 JSON 열기<input type="file" accept=".json" onChange={e=>void read(e.target.files?.[0])}/></label>
    <small>파일을 이 화면에서만 읽습니다. 재생·대역의 시간과 성공률은 로컬 측정입니다.</small>
    {issue&&<p role="alert">{issue}</p>}
    {groups.map((g,i)=><article className="lab-trial" key={i}>
      <b>{g.model} · {modes[g.mode]} · {g.group==="original"?"기존":"독립"} {g.results.length}문항</b>
      <dl>{Object.entries(metrics).map(([k,label])=><div key={k}><dt>{label}</dt>
        <dd>{g.metrics[k]==null?"산출 불가":(100*g.metrics[k]!).toFixed(1)+"%"}</dd></div>)}</dl>
      <p>주의 응답 {g.metrics.flagged_answers}건 · 중앙값 {g.metrics.median_ms} ms</p>
      {g.mode==="live"&&<p>입력 / 출력 {g.results.reduce((n,r)=>n+(r.tokens?.input_tokens||0),0)} /
        {" "+g.results.reduce((n,r)=>n+(r.tokens?.output_tokens||0),0)} 토큰 · 예상 USD {g.results.reduce((n,r)=>n+(r.estimated_usd||0),0).toFixed(5)}</p>}
    </article>)}</details>
  </>;
}
