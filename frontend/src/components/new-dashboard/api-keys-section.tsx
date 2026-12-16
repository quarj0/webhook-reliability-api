'use client';

import { useState, useRef, useEffect, type FormEvent, type Dispatch, type SetStateAction } from 'react';
import { Key, Plus, Copy, Check, RefreshCw, Ban, ShieldAlert, X, ChevronDown, Search } from 'lucide-react';

const AVAILABLE_SCOPES = [
  { id: 'webhooks:write', desc: 'Ingest and send webhook events' },
  { id: 'webhooks:read', desc: 'Read delivery logs and payloads' },
  { id: 'replay:execute', desc: 'Trigger manual and DLQ replays' },
  { id: 'destinations:manage', desc: 'Create, pause, and rotate endpoints' },
] as const;
type Scope = string;
type LiveKeyOptions = { canManage: boolean; canCreate: boolean; canEdit?: boolean; canDelete?: boolean; mutate: (action: 'create' | 'rotate' | 'revoke' | 'edit' | 'delete', payload: { name?: string; expires_days?: number; key_id?: string; confirmation_name?: string }) => Promise<{ id: string; key: string } | null> };
type ApiKeyRecord = { id: string; name: string; prefix: string; last4: string; scopes: Scope[]; createdAt: string; expiresAt: string | null; status: 'active' | 'revoked'; rotatedAt?: string; maskedKey?: string; standard?: boolean; expiryKnown?: boolean };
type Secret = { id: string; label: string; fullKey: string; action: 'created' | 'rotated' };
type Expiry = '30d' | '90d' | '365d' | 'never' | 'custom';
const DEFAULT_SCOPES: Scope[] = [];
const input = 'w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const secondary = 'inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800 cursor-pointer';
const primary = 'inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer';
const dateNow = () => new Date().toISOString().slice(0, 10);

function generateMockApiKey(environment: string) {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  const token = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  // Preview credentials are deliberately unusable as live credentials.
  const prefix = environment === 'Production' ? 'hs_preview_' : 'hs_test_';
  return { fullKey: prefix + token, prefix: prefix + token.slice(0, 6) + '...', last4: token.slice(-4) };
}

// The list is searchable and bounded so the key dialog stays compact as scopes grow.
function ScopePicker({ selected, onChange }: { selected: Scope[]; onChange: Dispatch<SetStateAction<Scope[]>> }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const root = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    search.current?.focus();
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, [open]);
  const filtered = AVAILABLE_SCOPES.filter(scope => (scope.id + ' ' + scope.desc).toLowerCase().includes(query.trim().toLowerCase()));
  return <div ref={root} className="space-y-2" onKeyDown={event => {
    if (event.key === 'Escape' && open) { event.preventDefault(); event.stopPropagation(); setOpen(false); trigger.current?.focus(); }
  }}>
    <label id="scope-picker-label" className="block text-xs text-zinc-400">Permissions (Scopes)</label>
    <button type="button" ref={trigger} aria-labelledby="scope-picker-label scope-picker-summary" aria-expanded={open} aria-controls="scope-picker-options" className={input + ' flex items-center justify-between gap-2 text-left'} onClick={() => { setQuery(''); setOpen(value => !value); }}>
      <span id="scope-picker-summary">{selected.length ? selected.length + ' permission' + (selected.length === 1 ? '' : 's') + ' selected' : 'Select permissions'}</span>
      <ChevronDown className={'w-4 h-4 shrink-0 text-zinc-400 transition-transform ' + (open ? 'rotate-180' : '')} />
    </button>
    {selected.length > 0 && <div className="flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">{selected.map(scope => <button type="button" key={scope} aria-label={'Remove ' + scope} onClick={() => onChange(prev => prev.filter(id => id !== scope))} className="inline-flex items-center gap-1.5 rounded-md bg-indigo-500/10 border border-indigo-500/20 px-2 py-1 text-[11px] font-mono text-indigo-200 hover:bg-indigo-500/20"><span>{scope}</span><X className="w-3 h-3"/></button>)}</div>}
    {open && <div id="scope-picker-options" className="rounded-lg border border-zinc-700 bg-[#111113] shadow-xl overflow-hidden">
      <div className="flex items-center gap-2 p-2 border-b border-zinc-800"><Search className="w-4 h-4 shrink-0 text-zinc-500"/><input ref={search} aria-label="Search permissions" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') event.preventDefault(); }} placeholder="Search permissions…" className="w-full min-w-0 bg-transparent px-1 py-1 text-xs text-zinc-100 outline-none" /></div>
      <div role="group" aria-label="Available permissions" className="max-h-48 overflow-y-auto p-1">{filtered.map(scope => <label key={scope.id} className={'flex cursor-pointer items-start gap-3 rounded-md px-2.5 py-2 hover:bg-zinc-800/60 ' + (selected.includes(scope.id) ? 'bg-indigo-500/10' : '')}><input type="checkbox" className="mt-0.5 accent-indigo-600" checked={selected.includes(scope.id)} onChange={() => onChange(prev => prev.includes(scope.id) ? prev.filter(id => id !== scope.id) : [...prev, scope.id])}/><span className="min-w-0 text-xs"><span className="block font-mono text-zinc-100">{scope.id}</span><span className="text-zinc-400">{scope.desc}</span></span></label>)}{filtered.length === 0 && <p className="p-3 text-xs text-zinc-500">No permissions found.</p>}</div>
      <div className="flex items-center justify-between border-t border-zinc-800 p-2"><button type="button" className="text-xs text-zinc-400 hover:text-zinc-100" onClick={() => onChange([])}>Clear selection</button><button type="button" className="text-xs text-indigo-300 hover:text-indigo-100" onClick={() => {setOpen(false);trigger.current?.focus();}}>Done</button></div>
    </div>}
  </div>;
}

export function ApiKeysSection({ environment, projectId, apiKeys, setApiKeys, live }: {
  environment: 'Production' | 'Testing'; projectId: string;
  apiKeys: ApiKeyRecord[]; setApiKeys: Dispatch<SetStateAction<ApiKeyRecord[]>>; live?: LiveKeyOptions;
}) {
  const [revealedSecret, setRevealedSecret] = useState<Secret | null>(null);
  const [copied, setCopied] = useState(false);
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [keyName, setKeyName] = useState('');
  const [selectedScopes, setSelectedScopes] = useState<Scope[]>(DEFAULT_SCOPES);
  const [expiryOption, setExpiryOption] = useState<Expiry>('90d');
  const [customExpiry, setCustomExpiry] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<ApiKeyRecord | null>(null);
  const [editName, setEditName] = useState('');
  const [editDays, setEditDays] = useState('');
  const [deleting,setDeleting] = useState<ApiKeyRecord | null>(null);
  const [deleteName,setDeleteName] = useState('');
  const [confirmation, setConfirmation] = useState<{ action: 'rotate' | 'revoke'; key: ApiKeyRecord } | null>(null);
  const dismiss = () => { setRevealedSecret(null); setCopied(false); setError(''); };
  async function create(e: FormEvent) {
    e.preventDefault();
    if (!projectId || !keyName.trim() || busy || (live ? !live.canCreate : !selectedScopes.length)) return;
    let expiresAt: string | null = null;
    if (expiryOption === 'custom') {
      if (!customExpiry || customExpiry <= dateNow()) { setError('Choose a future expiration date.'); return; }
      expiresAt = customExpiry;
    } else if (expiryOption !== 'never') {
      const d = new Date();
      d.setUTCDate(d.getUTCDate() + Number.parseInt(expiryOption));
      expiresAt = d.toISOString().slice(0, 10);
    }
    if (live) {
      const days = expiryOption === 'custom' ? Math.ceil((Date.parse(customExpiry) - Date.parse(dateNow())) / 86400000) : Number.parseInt(expiryOption);
      if (!Number.isInteger(days) || days < 1 || days > 3650) { setError('Choose an expiration between 1 and 3650 days.'); return; }
      setBusy(true); setError('');
      try {
        const result = await live.mutate('create', {name:keyName.trim(), expires_days:days});
        if (!result) throw new Error('No issued credential was returned.');
        setRevealedSecret({id:result.id,label:keyName.trim(),fullKey:result.key,action:'created'});
        setCopied(false); setIsCreateOpen(false); setKeyName('');
      } catch (error) { setError(error instanceof Error ? error.message : 'Could not create key.'); }
      finally { setBusy(false); }
      return;
    }
    const { fullKey, prefix, last4 } = generateMockApiKey(environment);
    const record: ApiKeyRecord = { id: crypto.randomUUID(), name: keyName.trim(), prefix, last4, scopes: [...selectedScopes], createdAt: dateNow(), expiresAt, status: 'active' };
    setApiKeys(prev => [record, ...prev]);
    setRevealedSecret({ id: record.id, label: record.name, fullKey, action: 'created' });
    setCopied(false); setError(''); setIsCreateOpen(false); setKeyName(''); setSelectedScopes(DEFAULT_SCOPES); setExpiryOption('90d'); setCustomExpiry('');
  }
  async function confirm() {
    if (!confirmation || busy) return;
    const { key, action } = confirmation;
    if (key.status !== 'active') return;
    if (live) {
      if (!live.canManage || (action === 'rotate' && key.standard !== true)) return;
      setBusy(true); setError('');
      try {
        const result = await live.mutate(action, {key_id:key.id});
        if (action === 'rotate') {
          if (!result) throw new Error('No rotated credential was returned.');
          setRevealedSecret({id:result.id,label:key.name,fullKey:result.key,action:'rotated'}); setCopied(false);
        } else if (revealedSecret?.id === key.id) dismiss();
        setConfirmation(null);
      } catch (error) { setError(error instanceof Error ? error.message : 'Could not update key.'); }
      finally { setBusy(false); }
      return;
    }
    if (action === 'rotate') {
      const { fullKey, prefix, last4 } = generateMockApiKey(environment);
      setApiKeys(prev => prev.map(k => k.id === key.id ? { ...k, prefix, last4, rotatedAt: dateNow() } : k));
      setRevealedSecret({ id: key.id, label: key.name, fullKey, action: 'rotated' }); setCopied(false); setError('');
    } else {
      setApiKeys(prev => prev.map(k => k.id === key.id ? { ...k, status: 'revoked' } : k));
      if (revealedSecret?.id === key.id) dismiss();
    }
    setConfirmation(null);
  }
  async function saveEdit(e: FormEvent) {
    e.preventDefault();
    if (!live?.canManage || !live.canEdit || !editing || busy) return;
    const name=editName.trim(), days=editDays.trim()?Number(editDays):undefined;
    if(!name || name.length>120 || (days!==undefined && (!Number.isInteger(days)||days<1||days>3650))) {setError('Enter a valid name and optional lifetime of 1–3650 days.');return;}
    const changes={...(name!==editing.name?{name}:{}),...(days!==undefined?{expires_days:days}:{})};
    if(!Object.keys(changes).length){setEditing(null);return;}
    setBusy(true);setError('');
    try{await live.mutate('edit',{key_id:editing.id,...changes});setEditing(null);}
    catch(e){setError(e instanceof Error?e.message:'Could not edit key.');}
    finally{setBusy(false);}
  }
  async function deleteKey(e: FormEvent){
    e.preventDefault();
    if(!live?.canManage||!live.canDelete||!deleting||deleteName!==deleting.name||busy)return;
    setBusy(true);setError('');
    try{await live.mutate('delete',{key_id:deleting.id,confirmation_name:deleteName});if(revealedSecret?.id===deleting.id)dismiss();setDeleting(null);}
    catch(e){setError(e instanceof Error?e.message:'Could not delete key.');}
    finally{setBusy(false);}
  }
  async function copy() {
    if (!revealedSecret) return;
    try { await navigator.clipboard.writeText(revealedSecret.fullKey); setCopied(true); setError(''); }
    catch { setError('Clipboard unavailable. Select and copy the secret manually.'); }
  }
  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div><h2 className="text-sm font-semibold text-zinc-100">{live ? 'Project API Keys' : 'Scoped Project API Keys'}</h2><p className="mt-1 text-xs text-zinc-400">{live ? 'Manage standard project credentials. Secrets are displayed once.' : 'Manage scoped keys for ' + environment + '. Secrets are displayed once. Preview credentials do not authenticate live requests.'}</p></div>
      <button type="button" className={primary} disabled={busy || (live ? !live.canCreate : false)} onClick={() => { dismiss(); setKeyName(''); setSelectedScopes(DEFAULT_SCOPES); setExpiryOption('90d'); setCustomExpiry(''); setIsCreateOpen(true); }}><Plus className="w-4 h-4" /> Create API Key</button>
    </div>
    {revealedSecret && <div role="status" className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/35 flex items-start gap-3">
      <ShieldAlert className="w-5 h-5 text-amber-300 shrink-0" />
      <div className="min-w-0 flex-1 space-y-2"><p className="text-sm font-semibold text-amber-200">Copy your {revealedSecret.action === 'rotated' ? 'rotated' : 'new'} API key for &quot;{revealedSecret.label}&quot; now</p><p className="text-xs text-amber-300">This secret will never be displayed again after dismissal or leaving this section.</p><div className="flex flex-wrap items-center gap-2"><code data-testid="one-time-api-key" className="min-w-0 break-all select-all font-mono text-xs text-zinc-100 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2">{revealedSecret.fullKey}</code><button type="button" onClick={copy} className={secondary}>{copied ? <Check className="w-3.5 h-3.5"/> : <Copy className="w-3.5 h-3.5"/>}{copied ? 'Copied' : 'Copy Secret'}</button></div>{error && <p role="alert" className="text-xs text-rose-300">{error}</p>}</div>
      <button type="button" aria-label="Dismiss secret banner" onClick={dismiss} className="p-1 text-zinc-400 hover:text-zinc-100"><X className="w-4 h-4"/></button>
    </div>}
    <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-x-auto">
      <table className="w-full text-left border-collapse"><thead><tr className="bg-[#0c0c0e] border-b border-zinc-800 text-[11px] font-mono uppercase text-zinc-500">{['Name & Token','Scopes','Expiration','Status','Actions'].map(h => <th className="px-4 py-3 whitespace-nowrap" key={h}>{h}</th>)}</tr></thead>
      <tbody className="divide-y divide-zinc-800/70 text-xs">{apiKeys.map(k => {
        const expired = k.expiresAt !== null && (live ? Date.parse(k.expiresAt) <= Date.now() : k.expiresAt < dateNow());
        const status = k.status === 'revoked' ? 'Revoked' : expired ? 'Expired' : 'Active';
        return <tr key={k.id}><td className="px-4 py-3"><div className="flex items-center gap-2 font-medium text-zinc-100"><Key className="w-3.5 h-3.5 text-zinc-500"/>{k.name}</div><div className="font-mono text-zinc-500 text-[11px] mt-1">{live ? k.maskedKey : <>{k.prefix}••••{k.last4}</>}</div></td><td className="px-4 py-3"><div className="flex flex-wrap gap-1.5">{live && k.standard === true && <span>Standard project permissions</span>}{live && k.standard === undefined && <span>Not reported</span>}{k.scopes.map(scope => <span key={scope} className="bg-indigo-500/10 text-indigo-300 px-2 py-1 rounded font-mono text-[11px]">{scope}</span>)}</div></td><td className="px-4 py-3 text-zinc-400 whitespace-nowrap">{live && k.expiryKnown === false ? 'Not reported' : k.expiresAt || 'No expiration'}</td><td className="px-4 py-3"><span className={status === 'Active' ? 'text-emerald-300' : 'text-rose-300'}>{status}</span></td><td className="px-4 py-3">{live && <div className="flex gap-2 mb-2">{status === 'Active' && <button type="button" className={secondary} disabled={busy||!live.canManage||!live.canEdit} onClick={()=>{setError('');setEditing(k);setEditName(k.name);setEditDays('');}}>Edit</button>}<button type="button" className={secondary+' text-rose-300'} disabled={busy||!live.canManage||!live.canDelete} onClick={()=>{setError('');setDeleting(k);setDeleteName('');}}>Delete</button></div>}{status === 'Active' ? <div className="flex gap-2"><button type="button" className={secondary} disabled={busy || (live ? !live.canManage || k.standard !== true : false)} onClick={() => {setError('');setConfirmation({action:'rotate',key:k});}}><RefreshCw className="w-3.5 h-3.5"/>Rotate</button><button type="button" className={secondary+' text-rose-300'} disabled={busy || (live ? !live.canManage : false)} onClick={() => {setError('');setConfirmation({action:'revoke',key:k});}}><Ban className="w-3.5 h-3.5"/>Revoke</button></div> : <span className="text-zinc-500">Deactivated</span>}</td></tr>;
      })}{!apiKeys.length && <tr><td colSpan={5} className="py-10 text-center text-zinc-500">No API keys in this environment yet.</td></tr>}</tbody></table>
    </div>
    {isCreateOpen && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label={live ? "Create API Key" : "Create Scoped API Key"} onSubmit={create} className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-5">
      <div className="flex justify-between items-center"><h3 className="text-sm font-semibold text-zinc-100">{live ? "Create API Key" : "Create Scoped API Key"}</h3><button type="button" aria-label="Close create key" disabled={busy} onClick={() => setIsCreateOpen(false)}><X className="w-4 h-4 text-zinc-400"/></button></div>
      <label className="block text-xs text-zinc-400 space-y-1"><span>Key Name</span><input className={input} required maxLength={100} value={keyName} onChange={e => setKeyName(e.target.value)} placeholder="e.g., Billing Service Ingestion"/></label>
      {live ? <p className="text-xs text-zinc-400">This key has standard project permissions. Custom restricted scopes are not available yet.</p> : <ScopePicker selected={selectedScopes} onChange={setSelectedScopes} />}
      <label className="block space-y-1 text-xs text-zinc-400"><span>Expiration</span><select aria-label="Expiration" className={input} value={expiryOption} onChange={e => setExpiryOption(e.target.value as Expiry)}><option value="30d">30 days</option><option value="90d">90 days (Recommended)</option><option value="365d">1 year</option><option value="custom">Custom date</option>{!live && <option value="never">No expiration</option>}</select></label>
      {expiryOption==='custom' && <label className="block space-y-1 text-xs text-zinc-400"><span>Custom expiration date</span><input className={input} type="date" required min={dateNow()} value={customExpiry} onChange={e => setCustomExpiry(e.target.value)}/></label>}
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={() => setIsCreateOpen(false)}>Cancel</button><button type="submit" className={primary} disabled={busy || !keyName.trim() || (live ? !live.canCreate : !selectedScopes.length)}>Generate Secret Key</button></div>
    </form></div>}
    {editing && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Edit API key" onSubmit={saveEdit} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold">Edit API key</h3><label className="block text-xs space-y-1">Key Name<input className={input} value={editName} maxLength={120} required onChange={e=>setEditName(e.target.value)}/></label><label className="block text-xs space-y-1">New Lifetime (days)<input className={input} type="number" min={1} max={3650} value={editDays} placeholder="Keep current expiration" onChange={e=>setEditDays(e.target.value)}/></label><p className="text-xs text-zinc-400">Leaving lifetime blank preserves the current expiration. Permissions and the secret do not change.</p>{error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={()=>setEditing(null)}>Cancel</button><button type="submit" className={primary} disabled={busy||!editName.trim()}>Save Key</button></div></form></div>}
    {deleting && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Delete API key" onSubmit={deleteKey} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold">Delete API key</h3><p className="text-xs text-zinc-400">Permanently delete this credential. Applications using it will lose access. Type the key name to confirm.</p><input aria-label="Confirm key name" className={input} required value={deleteName} onChange={e=>setDeleteName(e.target.value)}/>{error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={()=>setDeleting(null)}>Cancel</button><button type="submit" className="rounded-lg bg-rose-600 px-3 py-2 text-xs text-white disabled:opacity-50" disabled={busy||deleteName!==deleting.name}>Confirm Deletion</button></div></form></div>}
    {confirmation && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label={confirmation.action==='rotate'?'Rotate API key':'Revoke API key'} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold text-zinc-100">{confirmation.action==='rotate'?'Rotate':'Revoke'} &quot;{confirmation.key.name}&quot;?</h3><p className="text-xs text-zinc-400">{live ? (confirmation.action==='rotate' ? 'Rotate this live credential. The old key may stop working immediately.' : 'Revoke this live credential. Applications using it will lose access.') : (confirmation.action==='rotate'?'Replace the old preview credential and show a new one-time secret.':'Permanently deactivate this preview key.') + ' No live services are affected.'}</p>{error && <p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button type="button" disabled={busy} className={secondary} onClick={() => setConfirmation(null)}>Cancel</button><button type="button" className={confirmation.action==='revoke'?'rounded-lg bg-rose-600 px-3 py-2 text-xs text-white':primary} disabled={busy} onClick={confirm}>{confirmation.action==='rotate'?'Confirm Rotation':'Confirm Revocation'}</button></div></div></div>}
  </div>;
}
