// Paths are only grouping keys in this browser. Send file contents with fixed role names.
const roles={"report.json":"report","evidence.json":"evidence","verification_contract.json":"contract",
  "reproduction.json":"reproduction","replay.json":"replay","verifier.json":"replay"};
export async function readBatch(files) {
  const groups=new Map(), logs=[], checks=new Map();
  let total=0;
  for(const file of files) {
    const label=file.webkitRelativePath||file.name;
    const dir=label.slice(0,label.lastIndexOf("/")+1);
    const log=file.name.endsWith(".jsonl");
    const role=Object.hasOwn(roles,file.name)?roles[file.name]:null;
    if(!role&&!log)continue;
    total+=file.size;
    if(total>10*1024*1024)throw Error("선택한 자료가 10 MiB를 넘습니다.");
    const text=await file.text();
    if(log){logs.push({log:text});continue;}
    if(role==="replay"){
      const run=JSON.parse(text).run_id;
      if(!run||checks.has(run))throw Error("재판정 식별자가 없거나 중복됩니다.");
      checks.set(run,text);
      continue;
    }
    const entry=groups.get(dir)||{};
    if(role in entry)throw Error("같은 종류의 파일이 여러 개입니다. 실행별 폴더로 나눠 주세요.");
    entry[role]=text;
    groups.set(dir,entry);
  }
  const entries=Array.from(groups.values());
  for(const entry of entries){
    const id=JSON.parse(entry.report||entry.reproduction||"{}").run_id;
    if(checks.has(id)){entry.replay=checks.get(id);checks.delete(id);}
  }
  if(checks.size)throw Error("원본 보고서가 없는 재판정이 있습니다. 같은 실행 폴더를 선택하세요.");
  if(!entries.length&&!logs.length)throw Error("지원하는 보고서 또는 정제 로그가 없습니다.");
  return [...entries,...logs];
}
