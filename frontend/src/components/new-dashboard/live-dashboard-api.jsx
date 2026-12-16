'use client';

import { useState, useEffect, useCallback } from 'react';
import { ApiKeysSection } from './api-keys-section';

const root = '/api/dashboard/live';
const blankAccount = Object.freeze({ fullName: 'Account', email: '', id: '' });
const empty = Object.freeze([]);
const card = 'rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-2';
const text = v => typeof v === 'string' && v.length ? v : '—';
const count = v => typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v.toLocaleString() : '—';
const listOf = v => Array.isArray(v) ? v : Array.isArray(v?.results) ? v.results : null;
const readable = new Set(['overview', 'logs', 'destinations', 'security', 'billing']);

export async function liveRequest(path, options = {}) {
  const response = await fetch(path, {
    ...options, cache: 'no-store', credentials: 'same-origin',
    headers: { Accept: 'application/json', ...(options.body ? {'Content-Type':'application/json'} : {}), ...options.headers },
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) throw new Error(typeof data?.detail === 'string' ? data.detail : 'Backend request failed.');
  return data;
}

export function useLiveInventory(enabled) {
  const [state, setState] = useState({ status: 'loading', account: blankAccount, projects: empty, memberships: empty, error: '' });
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => {
    setState(prev => ({...prev, status:'loading'}));
    setVersion(v => v + 1);
  }, []);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    liveRequest(root, { signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      if (!data.user || !Array.isArray(data.projects) || !Array.isArray(data.memberships)) throw new Error('Invalid dashboard response.');
      const user = data.user;
      setState({
        status:'ready', error:'',
        account:{ id:user.id, email:user.email, fullName:[user.first_name,user.last_name].filter(Boolean).join(' ') || user.email || 'Account' },
        memberships:data.memberships,
        capabilities:data.capabilities,
        projects:data.projects.map(p => ({ id:p.id, name:p.name, slug:p.slug, environment:'Production', role:p.role, accountId:p.account_id, accountName:p.account_name })),
      });
    }).catch(error => {
      if (!controller.signal.aborted) setState({status:'error', account:blankAccount, projects:empty, memberships:empty, error:error.message || 'Workspace unavailable.'});
    });
    return () => controller.abort();
  }, [enabled, version]);
  return {...state, refresh};
}

function Notice({children}) { return <p role="status" className={card+' text-xs text-zinc-400'}>{children}</p>; }
function Metric({label, value}) { return <div className={card}><h3 className="text-xs text-zinc-400">{label}</h3><p className="text-xl font-semibold text-zinc-100">{value}</p></div>; }
function Grid({children}) { return <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">{children}</div>; }

export function LiveDashboardContent({ section, projectId, account, memberships, onNavigate }) {
  const [state, setState] = useState({loading:true, data:null, error:''});
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!projectId || !readable.has(section)) return;
    const controller = new AbortController();
    const params = new URLSearchParams({section,project:projectId});
    liveRequest(root+'?'+params, {signal:controller.signal}).then(data => {
      if (!controller.signal.aborted) setState({loading:false,data,error:''});
    }).catch(error => {
      if (!controller.signal.aborted) setState({loading:false,data:null,error:error.message || 'Data unavailable.'});
    });
    return () => controller.abort();
  }, [section,projectId,version]);
  if (section === 'account') return <section className={card}><h2 className="font-semibold text-sm">Personal Account</h2><p className="text-sm">{account.fullName}</p><p className="text-xs text-zinc-400 break-all">{account.email}</p></section>;
  if (section === 'workspace') return <Grid>{memberships.length ? memberships.map(m => <div className={card} key={m.account_id}><h2 className="font-semibold text-sm">{text(m.account_name)}</h2><p className="text-xs text-zinc-400">Your role: {text(m.role)}</p><p className="text-xs text-zinc-400">Project creation: {m.can_create_project === true ? 'Available' : m.can_create_project === false ? 'Unavailable' : ['owner','admin'].includes(m.role) ? 'Subject to backend limits' : 'Unavailable'}</p></div>) : <Notice>No workspace memberships found.</Notice>}</Grid>;
  if (!readable.has(section)) return <Notice>This section is not connected to a verified backend contract yet.</Notice>;
  if (!projectId) return <div className={card}><h2 className="font-semibold">Create your first project to start routing webhooks</h2><button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs" onClick={()=>onNavigate('projects')}>Open Projects Settings</button></div>;
  if (state.loading) return <Notice>Loading live data…</Notice>;
  if (state.error) return <Notice>{state.error} <button className="underline text-indigo-300" onClick={()=>{setState({loading:true,data:null,error:''});setVersion(v=>v+1);}}>Retry</button></Notice>;
  const data = state.data;
  if (section === 'overview' || section === 'billing') {
    const allowance = (section === 'overview' ? data?.usage : data)?.allowance;
    const metrics = data?.metrics;
    return <div className="space-y-5">
      {section === 'overview' && <><h2 className="text-sm font-semibold">Last 24 hours</h2>{metrics?.events ? <Grid><Metric label="Events" value={count(metrics.events.total)}/><Metric label="Delivered" value={count(metrics.events.delivered)}/><Metric label="Failed" value={count(metrics.events.failed)}/><Metric label="Pending" value={count(metrics.events.pending)}/></Grid> : <Notice>Delivery metrics unavailable.</Notice>}</>}
      <h2 className="text-sm font-semibold">Workspace allowance</h2>
      {allowance ? <Grid><Metric label="Plan" value={text(allowance.effective_plan)}/><Metric label="Events remaining" value={count(allowance.events_remaining)}/><Metric label="Event quota" value={count(allowance.event_quota)}/><Metric label="Flex credits remaining" value={count(allowance.flex_credits_remaining)}/></Grid> : <Notice>Usage unavailable.</Notice>}
    </div>;
  }
  if (section === 'security') return <LiveKeys projectId={projectId} initial={data}/>;
  const items = listOf(data);
  return <div className="space-y-5">
    {items === null ? <Notice>Inventory unavailable.</Notice> : items.length === 0 ? <Notice>No records found.</Notice> : <div className="rounded-xl border border-zinc-800 overflow-x-auto bg-[#111113]"><table className="w-full text-left text-xs"><thead className="text-zinc-500 uppercase"><tr>{(section === 'logs' ? ['Event','Destination','Status','Created'] : section === 'destinations' ? ['Name','URL','Status'] : ['Name','Token','Permissions','Expiration']).map(x=><th key={x} className="p-3">{x}</th>)}</tr></thead><tbody className="divide-y divide-zinc-800">{items.map((item,i)=><tr key={item.id || i}>
      {section === 'logs' ? <><td className="p-3">{text(item.event_type)}<div className="font-mono text-zinc-500">{text(item.id)}</div></td><td className="p-3">{text(item.destination_name)}</td><td className="p-3">{text(item.status)}</td><td className="p-3">{text(item.created_at)}</td></> : section === 'destinations' ? <><td className="p-3">{text(item.name)}</td><td className="p-3 break-all">{text(item.url)}</td><td className="p-3">{item.is_active === true ? 'Active' : item.is_active === false ? 'Paused' : 'Unknown'}</td></> : <><td className="p-3">{text(item.name)}</td><td className="p-3 font-mono">{text(item.masked_key)}</td><td className="p-3">{item.scopes === null ? 'Standard project permissions' : Array.isArray(item.scopes) ? item.scopes.join(', ') : 'Not reported'}</td><td className="p-3">{text(item.expires_at)}</td></>}
    </tr>)}</tbody></table></div>}
    {section === 'logs' && items !== null && <p className="text-xs text-zinc-400">Showing the first page of delivery history.</p>}
    {section === 'security' && <section className={card}><h2 className="text-sm font-semibold">Permissions (Scopes)</h2>{Array.isArray(data?.catalog?.scopes) ? <><p className="text-xs text-zinc-400">Restricted key issuance is not connected.</p><div className="max-h-60 overflow-y-auto space-y-2">{data.catalog.scopes.map(s=><div key={s.id} className="text-xs border-b border-zinc-800 pb-2"><code>{text(s.id)}</code> · {s.available === true ? 'Available' : 'Unavailable'}<p className="text-zinc-400">{text(s.description)}</p></div>)}</div></> : <p className="text-xs text-zinc-400">Scope catalog unavailable.</p>}</section>}
  </div>;
}

function LiveKeys({projectId, initial}) {
  const [snapshot,setSnapshot] = useState(initial);
  const [error,setError] = useState('');
  const keys = Array.isArray(snapshot?.keys) ? snapshot.keys.map(k => ({
    id:k.id, name:text(k.name), maskedKey:text(k.masked_key), prefix:'', last4:'',
    scopes:Array.isArray(k.scopes) ? k.scopes.filter(s=>typeof s==='string') : [],
    standard:k.scopes === null ? true : Array.isArray(k.scopes) ? false : undefined,
    createdAt:k.created_at, expiresAt:k.expires_at ?? null,
    expiryKnown:k.expires_at !== undefined,
    status:k.is_active === true && !k.revoked_at ? 'active' : 'revoked',
  })) : [];
  async function mutate(action,payload) {
    const result = await liveRequest(root,{method:'POST',body:JSON.stringify({key_action:action,project_id:projectId,...payload})});
    // Keep the one-time secret available even if the post-mutation read fails.
    try {
      const next = await liveRequest(root+'?'+new URLSearchParams({section:'security',project:projectId}));
      setSnapshot(next);setError('');
    } catch {
      setError('Change accepted, but the key inventory could not be refreshed. Reopen this section to refresh before another mutation.');
      setSnapshot(prev=>({...prev,canManage:false,create:false}));
    }
    return result;
  }
  if (!Array.isArray(snapshot?.keys)) return <Notice>API key inventory unavailable.</Notice>;
  return <div className="space-y-5">
    {error && <Notice>{error}</Notice>}
    <ApiKeysSection environment="Production" projectId={projectId} apiKeys={keys} setApiKeys={()=>{}} live={{canManage:snapshot.canManage===true,canCreate:snapshot.create===true,mutate}}/>
    <section className={card}><h2 className="text-sm font-semibold">Permissions (Scopes)</h2>{Array.isArray(snapshot?.catalog?.scopes) ? <><p className="text-xs text-zinc-400">Canonical backend scope catalog. Restricted issuance is not integrated.</p><div className="max-h-60 overflow-y-auto space-y-2">{snapshot.catalog.scopes.map(s=><div key={s.id} className="text-xs border-b border-zinc-800 pb-2"><code>{text(s.id)}</code> · {s.available===true?'Available':'Unavailable'}<p className="text-zinc-400">{text(s.description)}</p></div>)}</div></> : <p className="text-xs text-zinc-400">Scope catalog unavailable.</p>}</section>
  </div>;
}
