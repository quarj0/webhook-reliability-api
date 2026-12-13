import type { Usage } from "@/lib/types";
import styles from "./project-usage.module.css";

type Month = {period_start:string;events_ingested:number|null;events_delivered:number|null;events_failed:number|null;delivery_attempts:number|null};
const count=(value:unknown)=>typeof value==="number"&&Number.isSafeInteger(value)&&value>=0?value:null;
const format=(value:number|null)=>value===null?"—":value.toLocaleString("en-GB");
function month(value:unknown):Month|null{
  if(!value||typeof value!=="object")return null;
  const row=value as Record<string,unknown>;
  if(typeof row.period_start!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(row.period_start)||!Number.isFinite(Date.parse(row.period_start)))return null;
  return {period_start:row.period_start,events_ingested:count(row.events_ingested),events_delivered:count(row.events_delivered),events_failed:count(row.events_failed),delivery_attempts:count(row.delivery_attempts)};
}
const monthLabel=(value:string)=>new Date(value+"T00:00:00Z").toLocaleDateString("en-GB",{month:"short",year:"numeric",timeZone:"UTC"});

export function ProjectUsage({usage}:{usage:Usage}){
  const current=usage.current;
  const allowance=usage.allowance;
  const plan=allowance?.effective_plan??usage.subscription?.plan_code;
  // Older servers expose project-only quota figures under the same keys.
  // Only advertise shared scope when the workspace aggregation is explicit.
  const shared=count(allowance?.workspace_events_accepted)!==null&&count(allowance?.workspace_monthly_events)!==null;
  const scope=shared?"Workspace":"Project";
  const quota=count(allowance ? allowance.event_quota : current.event_quota);
  const remaining=count(allowance ? allowance.events_remaining : current.events_remaining);
  const used=quota!==null&&remaining!==null?Math.max(0,quota-remaining):null;
  const history=new Map<string,Month>();
  for(const raw of [...(Array.isArray(usage.history)?usage.history:[]),current]){
    const row=month(raw);if(row)history.set(row.period_start,row);
  }
  const rows=[...history.values()].sort((a,b)=>a.period_start.localeCompare(b.period_start)).slice(-12);
  const max=Math.max(1,...rows.map(row=>row.events_ingested??0));
  const metrics=[["Accepted events",count(current.events_ingested)],["Delivered",count(current.events_delivered)],["Failed",count(current.events_failed)],["Delivery attempts",count(current.delivery_attempts)]] as const;
  return <div className={styles.usage}>
    <section className={styles.allowance} aria-label={scope+" event allowance"}>
      <div className="workspace-card-head"><div><h3>{scope} event allowance</h3><p>{shared?"Shared across this workspace. Project activity is shown separately below.":"Allowance reported for this project. Workspace totals are not confirmed by this server."}</p></div>{plan&&<span className="workspace-badge">{plan.charAt(0).toUpperCase()+plan.slice(1)}</span>}</div>
      {quota!==null&&remaining!==null&&used!==null?<><div className={styles.allowanceValues}><strong>{format(used)} {shared?"used or reserved":"used"}</strong><span>{format(remaining)} remaining of {format(quota)}</span></div><progress aria-label={scope+" allowance consumed or reserved"} value={Math.min(used,quota)} max={quota||1}/></>:<p>Current event allowance is not reported by the server.</p>}
      {allowance?.flex_credits_remaining!=null&&<p>{format(count(allowance.flex_credits_remaining))} Flex credits remaining</p>}
      <small className="workspace-muted">{allowance?.allowance_window==="prepaid_period"?"Prepaid Team period":allowance?.allowance_type==="credits"?"Prepaid credits · not a monthly reset":allowance?.allowance_window==="calendar_month"?"Calendar-month allowance":"Allowance period not reported"}</small>
    </section>
    <div className={styles.metrics}>{metrics.map(([label,value])=><div key={label}><small>{label}</small><strong>{format(value)}</strong><span className="workspace-muted">Current calendar month</span></div>)}</div>
    <section aria-labelledby="usage-history-heading">
      <div className="workspace-card-head"><div><h3 id="usage-history-heading">Metered project usage</h3><p>Monthly accepted events · last 12 available periods</p></div></div>
      {rows.some(row=>row.events_ingested!==null)?<div className={styles.chart} role="img" aria-label="Monthly accepted event counts; exact values are in the usage breakdown table">
        {rows.map(row=><div className={styles.column} key={row.period_start}><span>{format(row.events_ingested)}</span><div className={styles.track}><div className={styles.bar} style={{height:row.events_ingested===null?"0%":Math.max(row.events_ingested?2:0,row.events_ingested/max*100)+"%"}}/></div><small>{monthLabel(row.period_start)}</small></div>)}
      </div>:<p className="workspace-muted">No monthly event history is available.</p>}
    </section>
    <section aria-labelledby="usage-breakdown-heading"><h3 id="usage-breakdown-heading">Usage breakdown</h3>
      <div className="workspace-scroll"><table className="workspace-table" aria-label="Monthly usage breakdown"><thead><tr><th scope="col">Month (UTC)</th><th scope="col">Accepted</th><th scope="col">Delivered</th><th scope="col">Failed</th><th scope="col">Attempts</th></tr></thead><tbody>{[...rows].reverse().map(row=><tr key={row.period_start}><th scope="row">{monthLabel(row.period_start)}</th><td>{format(row.events_ingested)}</td><td>{format(row.events_delivered)}</td><td>{format(row.events_failed)}</td><td>{format(row.delivery_attempts)}</td></tr>)}{!rows.length&&<tr><td colSpan={5}>No usage periods reported.</td></tr>}</tbody></table></div>
    </section>
  </div>;
}
