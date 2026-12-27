'use client';

import { useId, useRef, useState, type FormEvent } from 'react';
import { Plus, X } from 'lucide-react';
import { OneTimeSecretModal } from '@/components/one-time-secret-modal';
import { MANAGED_SOURCE_OPTIONS } from '@/lib/native-source-setup';
import { liveRequest } from './live-dashboard-api';

import { CompactSelect } from './compact-select';
import { NATIVE_SOURCE_GROUPS, type SourceGroups } from './native-source-catalog';

const input = 'w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const primary = 'inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white disabled:opacity-50';

export function NativeSourceForm({ groups, shopify, projectId, advertised, customSetupAvailable, referenceSetupAvailable = false, destinations, refresh }: {
  projectId: string;
  groups: SourceGroups;
  shopify: boolean;
  advertised: string[];
  customSetupAvailable: boolean;
  referenceSetupAvailable?: boolean;
  destinations: { id: string; name: string; status: string }[];
  refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [provider, setProvider] = useState('');
  const [referenceMode, setReferenceMode] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [customReceipt, setCustomReceipt] = useState<{secret:string;url:string} | null>(null);
  const pending = useRef(false);
  const title = useId();
  const form = useRef<HTMLFormElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const options: readonly (readonly [string,string])[] = [
    ...(customSetupAvailable ? [['custom','Custom HMAC'] as const] : []),
    ...(shopify ? [['shopify','Shopify'] as const] : []),
    ...MANAGED_SOURCE_OPTIONS.filter(([slug]) => advertised.includes(slug)),
  ];
  const active = destinations.filter(destination => destination.status === 'Active');
  const trusted = provider === 'custom' && referenceSetupAvailable && referenceMode;
  const catalog = new Map<string, {label:string;method:string}>();
  for (const group of [...NATIVE_SOURCE_GROUPS, ...groups]) {
    for (const [slug,label,method] of group.providers) catalog.set(slug,{label,method});
  }
  const available = options.some(([slug]) => slug === provider);
  const choices = [
    {label:'Available for setup', options:options.map(([value,label])=>({value,label}))},
    {label:'Other providers', options:Array.from(catalog, ([value,{label}])=>({value,label}))
      .filter(item=>!options.some(([slug])=>slug===item.value))
      .sort((a,b)=>a.label.localeCompare(b.label))},
  ].filter(group=>group.options.length);
  const canSubmit = available && (trusted || active.length > 0);
  function close() {
    if (pending.current) return;
    setOpen(false);
    button.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit || pending.current) return;
    const values = new FormData(event.currentTarget);
    const secret = values.get('signing_secret');
    const name = String(values.get('name') ?? '').trim();
    const destination = String(values.get('destination') ?? '');
    const referencePath = String(values.get('reference_path') ?? '').trim();
    if (!name || (provider !== 'custom' && (typeof secret !== 'string' || !secret.trim())) ||
        (!trusted && !active.some(option => option.id === destination))) return;
    const secretInput = form.current?.elements.namedItem('signing_secret');
    if (secretInput instanceof HTMLInputElement) secretInput.value = '';
    pending.current = true;
    setSaving(true);
    setError('');
    try {
      const result = await liveRequest('/api/dashboard/live', {
        method: 'POST',
        body: JSON.stringify({ ingress_action: 'create_source', project_id: projectId,
          name, provider, ...(provider === "custom" ? {} : {signing_secret: secret}),
          ...(trusted ? {routing: "reference", reference_path: referencePath} : {default_destination: destination}) }),
      });
      if (result?.source?.provider !== provider || result.source.runtime !== 'go' ||
          (trusted ? result.source.routing !== 'reference' : result.source.routing === 'reference') ||
          typeof result.source.ingest_url !== 'string') throw Error('Unconfirmed');
      if (provider === 'custom') {
        if (typeof result.signing_secret !== 'string' || !result.signing_secret.trim()) throw Error('Unconfirmed');
        setCustomReceipt({secret:result.signing_secret,url:result.source.ingest_url});
      }
      setOpen(false);
      setConfirmed(true);
      refresh();
    } catch {
      setError('Source creation could not be confirmed. Check the inventory before trying again.');
      refresh();
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  return <>
    <button ref={button} type="button" className={primary} onClick={() => {
      setConfirmed(false); setError(''); setReferenceMode(false); setProvider(choices[0]?.options[0]?.value ?? ''); setOpen(true);
    }}><Plus className="size-3.5" aria-hidden="true" />New Source</button>
    {confirmed && <p role="status" className="text-xs text-zinc-300">Source saved. Check the source inventory for its callback URL.</p>}
    {customReceipt && <OneTimeSecretModal secret={customReceipt.secret} title="Custom HMAC signing secret" description="Copy this one-time secret for signing requests to your inbound URL. It will not be shown again." copyLabel="Copy signing secret" extraAction={{label:"Copy ingestion URL",copyValue:customReceipt.url,onClick:()=>{}}} onDone={()=>setCustomReceipt(null)} />}
    {open && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <form ref={form} onSubmit={submit} role="dialog" aria-modal="true" aria-labelledby={title}
        onKeyDown={event => { if (event.key === 'Escape') close(); }}
        className="max-h-[90dvh] w-full max-w-md space-y-4 overflow-y-auto rounded-xl border border-zinc-800 bg-[#111113] p-5">
        <div className="flex items-center justify-between">
          <h3 id={title} className="text-sm font-semibold">Create Inbound Webhook Source</h3>
          <button type="button" aria-label="Close source setup" disabled={saving} onClick={close}><X className="size-4" /></button>
        </div>
        <fieldset disabled={saving} className="grid gap-1 text-xs">
          <legend>Provider</legend>
          <CompactSelect label="Provider" value={provider} groups={choices}
            onChange={value=>{setProvider(value);setReferenceMode(false);}} />
        </fieldset>
        <label className="grid gap-1 text-xs">Source Display Name
          <input className={input} name="name" maxLength={120} required disabled={saving} autoFocus />
        </label>
        {!available ? <p className="text-xs text-zinc-400">{catalog.get(provider)?.method} · Setup is currently unavailable.</p> : provider !== "custom" ? <label className="grid gap-1 text-xs">Provider Signing Secret
          <input className={input} name="signing_secret" placeholder={provider === "standard_webhooks" ? "whsec_…" : undefined} key={provider} type="password" autoComplete="new-password" maxLength={255} required disabled={saving} />
        </label> : <p className="text-xs text-zinc-400">Hookstride generates a one-time HMAC signing secret.</p>}
        {provider === "custom" && referenceSetupAvailable && <label className="grid gap-1 text-xs">Routing method
          <select className={input} disabled={saving} value={trusted ? "reference" : "rules"}
            onChange={event => setReferenceMode(event.target.value === "reference")}>
            <option value="rules">Event rules</option>
            <option value="reference">Trusted reference</option>
          </select>
        </label>}
        {trusted ? <label className="grid gap-1 text-xs">Signed reference field (optional)
          <input className={input} name="reference_path" maxLength={160} disabled={saving} placeholder="data.reference" />
          <span className="text-zinc-400">Before sending events, add a binding under Routing. Unknown references are never broadcast.</span>
        </label> : <label className="grid gap-1 text-xs">Destination
          <select className={input} name="destination" defaultValue="" required disabled={saving}>
            <option value="" disabled>Select an active destination</option>
            {active.map(destination => <option key={destination.id} value={destination.id}>{destination.name}</option>)}
          </select>
        </label>}
        {!trusted && !active.length && <p role="status" className="text-xs">Add an active destination in this project before creating a source.</p>}
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="rounded-lg px-3 py-2 text-xs" disabled={saving} onClick={close}>Cancel</button>
          <button type="submit" className={primary} disabled={!canSubmit || saving}>{saving ? 'Saving…' : 'Provision Source URL'}</button>
        </div>
      </form>
    </div>}
  </>;
}
