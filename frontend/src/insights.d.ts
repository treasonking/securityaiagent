type WindowPair={time_range:string[];comparison_range:string[]};
export function caveats(a:{text:string;rows:string[][];limitation?:string;coverage?:string}):{limit:string;coverage:string};
export function deliveryLabel(a:Insight):string;
export type Insight={
  delivery?:"model"|"partial"|"server"|"api_error"|"clarify"|"insufficient";
  rejected_claims?:number;
  sentences?:{fact_id:string;kind:string;authored:boolean}[];
  fact_catalog?:{fact_id:string;label:string;unit:string;observation_scope:string;value:string|number}[];
  used_facts?:{fact_id:string;kind:string}[];
  analysis_plan?:WindowPair&{nature:string;source:string;requested_detail_level:string;follow_up_context:boolean};
  choices?:Record<"screen"|"question",WindowPair>;
  clarification_required?:boolean;
  incidents?:{id:string;label:string}[];
  evidence_events?:{at:string;id:string|number}[];
};
type Tokens={requests:number;input_tokens:number;output_tokens:number};
export type Usage={method?:string;metrics:{model:string|null;total_tokens:number;elapsed_ms:number;price_date:string|null;estimated_usd:number|null};usage:Tokens;status:string;error:string|null};
export type Rating={rating?:number;claim?:"yes"|"no"|""};
export type Review=Record<string,Rating>;
export type Trial={version:2|3;mode:"live"|"double"|"offline";model:string|null;
  planned?:number;size?:"quick"|"standard"|"full";dataset?:string;stop_reason?:string|null;complete?:boolean;
  results:{id:string;question:string;text:string;rows:string[][];status:string;limitation:string|null;
  delivery?:string;review_draft?:string;review_server?:string;author?:string;category?:string;error?:string|null;evidence?:{refs?:unknown};hypothesis?:string;warnings?:unknown;
  elapsed_ms:number;cost:number|null;usage:Tokens|null;checks:Record<string,boolean|null>;passed:boolean;
  observations:Record<string,unknown>;expected:unknown;plan:unknown}[]};
export function matchTrials(trials:Trial[]):[string,string][];
export function quality(trial:Trial, reviews?:Review):{
  counts:Record<string,[number,number]>;average:number|null;p50:number|null;p95:number|null;
  duplicate:number|null;cost:number|null;tokens:number|null;meanCost:number|null;total:number|null;
  failed:string[];misunderstood:string[];rated:number;flagged:number
};
export function parseTrial(data:string):Trial;
export function interval(range?:string[]):string;
export function requestText(text:string,level:string):string;
export function copyAnswer(a:NonNullable<import("./ControlCenter").Saved["answer"]>):string;
