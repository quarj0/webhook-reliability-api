"use client";

import {useRef,useState} from "react";
import Link from "next/link";

type Group = {id:string;destination:string;error:string;events:{id:string;event_type:string}[]};
type Batch = {request_id:string;event_ids:string[]};

export function IssueBulkReplay({projectId,groups,limit}:{projectId:string;groups:Group[];limit:number}) {
  const [selected,setSelected] = useState<string[]>([]);
  const [queued,setQueued] = useState<string[]>([]);
  const [batch,setBatch] = useState<Batch|null>(null);
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const inFlight = useRef(false);
  const all = groups.flatMap(group=>group.events.map(event=>event.id)).filter(id=>!queued.includes(id));
  const locked = busy || batch !== null;
  function toggle(ids:string[],checked:boolean) {
    if (locked) return;
    setSelected(old=>checked ? [...new Set([...old,...ids.filter(id=>!queued.includes(id))])].slice(0,limit) : old.filter(id=>!ids.includes(id)));
  }
  async function replay() {
    if (inFlight.current || (!batch && !selected.length)) return;
    if (!batch && !window.confirm("Replay "+selected.length+" failed deliveries? This creates new deliveries and consumes event allowance. Confirm the receiver can safely handle duplicates.")) return;
    const current = batch ?? {request_id:crypto.randomUUID(),event_ids:[...selected]};
    inFlight.current = true;
    setBatch(current);
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch("/api/projects/"+projectId+"/events/bulk-replay", {
        method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify(current),signal:AbortSignal.timeout(20000),
      });
      const data = await response.json();
      if (response.ok && data.queued === current.event_ids.length) {
        setQueued(old=>[...new Set([...old,...current.event_ids])]);
        setSelected([]);
        setBatch(null);
        setMessage(data.queued+" deliveries queued for replay. Delivery success is not yet confirmed.");
      } else if ([400,401,402,403,404,409,429].includes(response.status)) {
        setBatch(null);
        setMessage(typeof data.detail === "string" ? data.detail : "Bulk replay was rejected. Check permissions, quota and event status.");
      } else {
        setMessage("The result is unconfirmed. Retry the same request to avoid duplicate replay.");
      }
    } catch {
      setMessage("The result is unconfirmed. Retry the same request to avoid duplicate replay.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  return <section className="workspace-card hs-bulk-replay" aria-label="Bulk replay">
    <h3>Bulk replay</h3>
    <p>Select one or more failure groups or individual deliveries. Each request can queue up to {limit} deliveries. Queued deliveries are not selected again.</p>
    <div className="workspace-actions">
      <button type="button" className="workspace-button workspace-button-alt" disabled={locked || !all.length} onClick={()=>setSelected(all.slice(0,limit))}>Select up to {Math.min(limit,all.length)}</button>
      <button type="button" className="workspace-button workspace-button-alt" disabled={locked || !selected.length} onClick={()=>setSelected([])}>Clear selection</button>
      <button type="button" className="workspace-button" disabled={busy || (!selected.length && !batch)} onClick={()=>void replay()}>{busy?"Queuing…":batch?"Retry same request":"Replay "+selected.length+" selected"}</button>
      <span role="status">{selected.length} selected</span>
    </div>
    {message && <p role="status">{message} <Link href={"/dashboard/projects/"+projectId+"/events?origin=replay"}>View replay logs</Link></p>}
    <div className="item-list">
      {groups.map(group=>{
        const ids=group.events.map(event=>event.id).filter(id=>!queued.includes(id));
        return <details key={group.id} className="workspace-card">
          <summary>{group.destination} · {ids.length} available of {group.events.length} failures</summary>
          <p>{group.error}</p>
          <label><input type="checkbox" disabled={locked || !ids.length || (selected.length>=limit && !ids.some(id=>selected.includes(id)))} checked={ids.length>0 && ids.every(id=>selected.includes(id))} onChange={event=>toggle(ids,event.target.checked)}/> Select group (up to remaining batch capacity)</label>
          {group.events.map(event=><div key={event.id}><label><input type="checkbox" checked={selected.includes(event.id)} disabled={locked || queued.includes(event.id) || (selected.length>=limit && !selected.includes(event.id))} onChange={change=>toggle([event.id],change.target.checked)}/> {event.event_type}</label> · <Link href={"/dashboard/projects/"+projectId+"/events/"+event.id}>Inspect</Link>{queued.includes(event.id)&&" · Replay queued"}</div>)}
        </details>;
      })}
    </div>
  </section>;
}
