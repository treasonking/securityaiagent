type WindowPair={time_range:string[];comparison_range:string[]};
export type Insight={
  analysis_plan?:WindowPair&{nature:string;source:string;requested_detail_level:string;follow_up_context:boolean};
  choices?:Record<"screen"|"question",WindowPair>;
  clarification_required?:boolean;
  incidents?:{id:string;label:string}[];
  evidence_events?:{at:string;id:string|number}[];
};
type Tokens={requests:number;input_tokens:number;output_tokens:number};
export type Usage={metrics:{model:string|null;total_tokens:number;elapsed_ms:number;price_date:string|null;estimated_usd:number|null};usage:Tokens;status:string;error:string|null};
export type Trial={mode:"live"|"double"|"offline";model:string|null;results:{id:string;question:string;text:string;rows:string[][];status:string;limitation:string|null;elapsed_ms:number;cost:number|null;usage:Tokens|null;checks:Record<string,boolean|null>;passed:boolean;observations:Record<string,unknown>;expected:unknown;plan:unknown}[]};
export function parseTrial(data:string):Trial;
export function interval(range?:string[]):string;
export function requestText(text:string,level:string):string;
export function copyAnswer(a:NonNullable<import("./ControlCenter").Saved["answer"]>):string;
