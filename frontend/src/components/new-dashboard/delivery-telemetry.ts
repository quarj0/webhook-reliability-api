type Delivery = { timestamp:string; status:string; httpCode:number; latencyMs:number };
type Bucket = { label:string; delivered:number; retried:number; failed:number };
const windows:Record<string,{duration:number,buckets:number}> = {
  '1h':{duration:3600000,buckets:6}, '24h':{duration:86400000,buckets:6}, '7d':{duration:604800000,buckets:7}, '90d':{duration:7776000000,buckets:6}, '30d':{duration:2592000000,buckets:6},
};
function inWindow(events:Delivery[],now:number,window:string) {
  const config=windows[window]||windows['24h'];
  return events.filter(e=>{const time=Date.parse(e.timestamp);return Number.isFinite(time)&&time>=now-config.duration&&time<=now;});
}
export function summarizeDeliveries(events:Delivery[],now:number,window:string){
  const values=inWindow(events,now,window);
  const delivered=values.filter(e=>e.status==='Delivered').length;
  const latencies=values.map(e=>e.latencyMs).filter(x=>Number.isFinite(x)&&x>=0).sort((a,b)=>a-b);
  return {accepted:values.length,successRate:values.length?100*delivered/values.length:0,p95:latencies.length?latencies[Math.ceil(latencies.length*.95)-1]:null};
}
export function buildTrafficSeries(events:Delivery[],window:string,now:number):Bucket[]{
  const {duration,buckets}=windows[window]||windows['24h'];
  const width=duration/buckets, start=now-duration;
  const rows=Array.from({length:buckets},(_,i)=>({label:i===buckets-1?'Now':window==='1h'?'-'+Math.round((duration-(i+1)*width)/60000)+'m':window==='24h'?'-'+Math.round((duration-(i+1)*width)/3600000)+'h':'-'+Math.round((duration-(i+1)*width)/86400000)+'d',delivered:0,retried:0,failed:0}));
  for(const e of inWindow(events,now,window)){
    const row=rows[Math.min(buckets-1,Math.max(0,Math.floor((Date.parse(e.timestamp)-start)/width)))];
    if(e.status==='Delivered')row.delivered++;else if(e.status==='Retrying')row.retried++;else if(e.status==='Failed / DLQ')row.failed++;
  }
  return rows;
}
export function relativeEventTime(timestamp:string,now:number){
  const age=Math.max(0,Math.floor((now-Date.parse(timestamp))/1000));
  if(!Number.isFinite(age))return '—';
  return age<60?'just now':age<3600?Math.floor(age/60)+'m ago':age<86400?Math.floor(age/3600)+'h ago':Math.floor(age/86400)+'d ago';
}
