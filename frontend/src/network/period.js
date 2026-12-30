export const states={new:"신규",reviewing:"검토 중",check:"확인 필요",normal:"정상 활동",resolved:"해결 완료",held:"판단 보류"};
export const levels={high:"높음",medium:"보통",low:"낮음"};
export const periods={today:"오늘", "24h":"최근 24시간",week:"최근 7일",custom:"기간 지정"};
export function reportWindow({period,nature},dates){
  if(!Object.hasOwn(periods,period)||!["actual","synthetic"].includes(nature))return null;
  if(period!=="custom")return {period,nature};
  const [start,end]=dates.map(v=>Math.floor(Date.parse(v)/1000));
  return start>=86400 && end<=4102444800 && end>start && end-start<=90*86400 ? {period,nature,start,end}:null;
}

export function orderedTimeline(logs,alerts){
  return [...logs,...alerts.map(a=>({id:a.id,at:a.last_at,label:a.title}))].sort((a,b)=>a.at-b.at);
}
