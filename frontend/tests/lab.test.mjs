import test from "node:test";
import assert from "node:assert/strict";
import {readBatch} from "../src/lab.js";
const file=(name,path,body)=>({name,webkitRelativePath:path+"/"+name,size:body.length,text:async()=>body});
test("folder groups files without forwarding paths or unrelated files",async()=>{
 const r='{"run_id":"a"}';
 const rows=await readBatch([file("report.json","private/run_a",r),file("replay.json","private",r),
   file("evidence.json","private/run_a","[]"),file("other.py","private","ignored"),
   file("report.json","elsewhere",'{"run_id":"b"}'),file("defense.jsonl","elsewhere","x")]);
 assert.deepEqual(rows,[{report:r,evidence:"[]",replay:r},{report:'{"run_id":"b"}'},{log:"x"}]);
});
test("do not discard duplicate or unbound evidence",async()=>{
 const f=file("report.json","x","{}");
 await assert.rejects(readBatch([f,f]));
 await assert.rejects(readBatch([file("replay.json","x",'{"run_id":"x"}')]));
 await assert.rejects(readBatch([{...f,size:11*1024*1024}]));
});
