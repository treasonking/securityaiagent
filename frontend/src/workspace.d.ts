import type {Cursor} from "./log-selection.js";
export type Selection = {workspace:true;runs:string[];analysis:string|null;number:number;start:string|null;end:string|null};
export function filtered<T>(rows:T[], conditions:Record<string,string>):T[];
export function selectionKey(runs:string[],cursor:Cursor|null,range:string[]): Selection;
export function restoreRuns(value:string|null):string[];
