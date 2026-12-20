'use client';

import { useId, useRef, useState, type FormEvent } from 'react';
import { Plus, X } from 'lucide-react';
import { MANAGED_SOURCE_OPTIONS } from '@/lib/native-source-setup';
import { liveRequest } from './live-dashboard-api';

const input = 'w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const primary = 'inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white disabled:opacity-50';

export function NativeSourceForm({ projectId, advertised, destinations, refresh }: {
  projectId: string;
  advertised: string[];
  destinations: { id: string; name: string; status: string }[];
  refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [provider, setProvider] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const pending = useRef(false);
  const title = useId();
  const form = useRef<HTMLFormElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const options = MANAGED_SOURCE_OPTIONS.filter(([slug]) => advertised.includes(slug));
  const active = destinations.filter(destination => destination.status === 'Active');
  const canSubmit = options.some(([slug]) => slug === provider) && active.length > 0;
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
    if (!name || typeof secret !== 'string' || !secret.trim() ||
        !active.some(option => option.id === destination)) return;
    const secretInput = form.current?.elements.namedItem('signing_secret');
    if (secretInput instanceof HTMLInputElement) secretInput.value = '';
    pending.current = true;
    setSaving(true);
    setError('');
    try {
      const result = await liveRequest('/api/dashboard/live', {
        method: 'POST',
        body: JSON.stringify({ ingress_action: 'create_source', project_id: projectId,
          name, provider, signing_secret: secret, default_destination: destination }),
      });
      if (result?.source?.provider !== provider || result.source.runtime !== 'go' ||
          typeof result.source.ingest_url !== 'string') throw Error('Unconfirmed');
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
    <button ref={button} type="button" className={primary} disabled={!options.length} onClick={() => {
      setConfirmed(false); setError(''); setProvider(options[0]?.[0] ?? ''); setOpen(true);
    }}><Plus className="size-3.5" aria-hidden="true" />New Source</button>
    {confirmed && <p role="status" className="text-xs text-zinc-300">Source saved. Check the source inventory for its callback URL.</p>}
    {open && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
      <form ref={form} onSubmit={submit} role="dialog" aria-modal="true" aria-labelledby={title}
        onKeyDown={event => { if (event.key === 'Escape') close(); }}
        className="max-h-[90dvh] w-full max-w-md space-y-4 overflow-y-auto rounded-xl border border-zinc-800 bg-[#111113] p-5">
        <div className="flex items-center justify-between">
          <h3 id={title} className="text-sm font-semibold">Create Inbound Webhook Source</h3>
          <button type="button" aria-label="Close source setup" disabled={saving} onClick={close}><X className="size-4" /></button>
        </div>
        <label className="grid gap-1 text-xs">Provider
          <select className={input} disabled={saving} required value={options.some(([slug]) => slug === provider) ? provider : ''} onChange={event => setProvider(event.target.value)}>
            <option value="" disabled>Select provider</option>
            {options.map(([slug, name]) => <option key={slug} value={slug}>{name}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs">Source Display Name
          <input className={input} name="name" maxLength={120} required disabled={saving} autoFocus />
        </label>
        <label className="grid gap-1 text-xs">Provider Signing Secret
          <input className={input} name="signing_secret" key={provider} type="password" autoComplete="new-password" maxLength={255} required disabled={saving} />
        </label>
        <label className="grid gap-1 text-xs">Destination
          <select className={input} name="destination" defaultValue="" required disabled={saving}>
            <option value="" disabled>Select an active destination</option>
            {active.map(destination => <option key={destination.id} value={destination.id}>{destination.name}</option>)}
          </select>
        </label>
        {!active.length && <p role="status" className="text-xs">Add an active destination in this project before creating a source.</p>}
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="rounded-lg px-3 py-2 text-xs" disabled={saving} onClick={close}>Cancel</button>
          <button type="submit" className={primary} disabled={!canSubmit || saving}>{saving ? 'Saving…' : 'Provision Source URL'}</button>
        </div>
      </form>
    </div>}
  </>;
}
