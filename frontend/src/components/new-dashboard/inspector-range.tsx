"use client";
import { useState } from "react";

export type DateRange = { from: string; to: string; preset: string };
export const allHistory: DateRange = {from:"",to:"",preset:"all"};
const control = "rounded-lg border border-zinc-800 bg-[#09090b] px-2 py-2 text-xs text-zinc-300 [color-scheme:dark]";

export function InspectorRange({range,change,days}: {
  range:DateRange; change:(next:DateRange)=>void; days:number;
}) {
  const [custom,setCustom]=useState(false);
  const [from,setFrom]=useState(range.from);
  const [to,setTo]=useState(range.to);
  const [now,setNow]=useState(Date.now);
  const date=(ago:number)=>new Date(now-ago*86400000).toISOString().slice(0,10);
  const today=date(0);
  const earliest=date(Math.max(1,days || 1));
  const presets=[["all","All retained"],["today","Today"],["yesterday","Yesterday"],
    ...[7,30,90].filter(n=>days>=n).map(n=>[String(n),"Last "+n+" days"]),["custom","Custom dates"]];
  return <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
    <label>Time range <select className={control} aria-label="Time range" value={custom?"custom":range.preset}
      onFocus={()=>setNow(Date.now())} onChange={e=>{
        const preset=e.target.value;
        if(preset==="custom"){setCustom(true); setFrom(range.from||today); setTo(range.to||today); return;}
        setCustom(false);
        change(preset==="all"?allHistory:{preset,from:date(preset==="today"?0:preset==="yesterday"?1:Number(preset)-1),
          to:preset==="yesterday"?date(1):today});
      }}>
      {presets.map(([key,label])=><option value={key} key={key}>{label}</option>)}
    </select></label>
    {(custom || range.preset==="custom") && <>
      <label>From <input className={control} type="date" min={earliest} max={today} value={from} onChange={e=>setFrom(e.target.value)}/></label>
      <label>To <input className={control} type="date" min={from||earliest} max={today} value={to} onChange={e=>setTo(e.target.value)}/></label>
      <button type="button" className="rounded-lg bg-indigo-600 px-3 py-2 text-white disabled:opacity-50"
        disabled={!from||!to||from>to||from<earliest||to>today}
        onClick={()=>{change({from,to,preset:"custom"});setCustom(false);}}>Apply dates</button>
      {from && to && from>to && <span role="alert">End date must be on or after start date.</span>}
    </>}
    <span>{range.from ? range.from+(range.to===range.from?"":" – "+range.to)+" · " : ""}UTC</span>
  </div>;
}
