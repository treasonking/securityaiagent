export const states:Record<"new"|"reviewing"|"check"|"normal"|"resolved"|"held",string>;
export const levels:Record<"high"|"medium"|"low",string>;
export const periods:Record<"today"|"24h"|"week"|"custom",string>;
export type Period={period:keyof typeof periods|"case";nature:"actual"|"synthetic";start?:number;end?:number;case_id?:string};
export function orderedTimeline(logs:{at:number;label:string;id:number}[],alerts:{last_at:number;id:string;title:string}[]):{at:number;id:number|string;label:string}[];
export function reportWindow(window:Period,dates:string[]):Period|null;
