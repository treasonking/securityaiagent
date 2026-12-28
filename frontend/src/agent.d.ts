export function active(status?:string):boolean;
export function replaceJob<T extends {id:string}>(jobs:T[], job:T):T[];
export function memo(job:{status:string;steps:{name:string;summary:string}[]}):string;
