'use client';

import { RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import { parseAnalyticsInventory, type AnalyticsInventory, type AnalyticsProject } from '@/lib/analytics-projects';
import { historyRanges } from "@/lib/delivery-throughput";
import { parseAdvancedAnalytics, analyticsContractHeader, analyticsHistogramContract, type AnalyticsSnapshot, type AnalyticsWindow } from '@/lib/advanced-analytics';
import { AnalyticsReport } from './analytics-report';

const card = 'rounded-xl bg-[#111113] border border-zinc-800 p-4 sm:p-5 min-w-0';
const button = 'rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800';

function AnalyticsRefresh({ disabled, onClick }: { disabled?: boolean; onClick: () => void }) {
  return <button type="button" disabled={disabled} onClick={onClick}
    aria-label="Refresh analytics" title="Refresh analytics" className="inline-flex size-8 shrink-0 items-center justify-center rounded-md border border-zinc-800 text-zinc-400 hover:bg-zinc-800 hover:text-white disabled:opacity-50">
    <RefreshCw size={14} aria-hidden="true" />
  </button>;
}

type ApiResult = { status: number; body: unknown };
async function requestAnalytics(query: URLSearchParams, controller: AbortController): Promise<ApiResult> {
  const response = await fetch('/api/dashboard/live' + (query.size ? '?' + query : ''), {
    method: 'GET', credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: 'application/json', ...(query.get('section')==='advanced-analytics' ? {[analyticsContractHeader]:analyticsHistogramContract}: {}) },
    signal: AbortSignal.any([controller.signal, AbortSignal.timeout(query.size ? 30_000 : 15_000)]),
  });
  return { status: response.status, body: await response.json().catch(() => null) };
}

function statusMessage(status: number) {
  return status === 401 ? 'Your session expired. Sign in again.' :
    status === 403 ? 'You do not have permission to view this project’s analytics.' :
    status === 404 ? 'This production project or analytics endpoint is unavailable.' :
    status === 429 ? 'Too many requests. Wait a moment and try again.' :
    'Analytics could not be loaded for this time range. Try again.';
}

type InventoryState = { generation: number; data?: AnalyticsInventory; message?: string };
function useInventory(generation: number) {
  const [state, setState] = useState<InventoryState>();
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      // Strict-mode cleanup or immediate navigation can cancel before a query
      // begins. Do not submit a redundant expensive read for an abandoned scope.
      await Promise.resolve();
      if (controller.signal.aborted) return;
      try {
        const result = await requestAnalytics(new URLSearchParams(), controller);
        if (controller.signal.aborted) return;
        if (result.status !== 200) { setState({ generation, message: statusMessage(result.status) }); return; }
        const data = parseAnalyticsInventory(result.body);
        setState(data ? { generation, data } : { generation, message: 'Your live project inventory could not be verified.' });
      } catch {
        if (!controller.signal.aborted) setState({ generation, message: 'Your production projects could not be loaded. Try again.' });
      }
    })();
    return () => controller.abort();
  }, [generation]);
  return state?.generation === generation ? state : undefined;
}

type ReportState = { key: string; data?: AnalyticsSnapshot; message?: string; denied?: boolean };
function useAnalytics(scope: string, project: Pick<AnalyticsProject, 'id' | 'accountId' | 'role' | 'plan' | 'included'>, window: AnalyticsWindow, generation: number) {
  const key = JSON.stringify([scope, project.id, project.accountId, project.role, project.plan, project.included, window]);
  const [state, setState] = useState<ReportState>();
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let pending = false;
    let stopped = false;
    let due = 0;
    const update = async () => {
      if (pending || stopped || document.hidden || Date.now() < due) return;
      pending = true;
      clearTimeout(timer);
      let delay = 60_000;
      // Strict-mode cleanup or immediate navigation can cancel before a query
      // begins. Do not submit a redundant expensive read for an abandoned scope.
      await Promise.resolve();
      if (controller.signal.aborted) return;
      try {
        const result = await requestAnalytics(new URLSearchParams({ section: 'advanced-analytics', project: project.id, window }), controller);
        if (controller.signal.aborted) return;
        if (result.status !== 200) {
          const denied = result.status === 403 && typeof result.body === 'object' && result.body !== null &&
            'code' in result.body && result.body.code === 'PLAN_FEATURE_REQUIRED';
          const tooLarge = result.status === 503 && typeof result.body === 'object' && result.body !== null &&
            'code' in result.body && result.body.code === 'ANALYTICS_WINDOW_TOO_LARGE';
          stopped = [401, 403, 404].includes(result.status) || tooLarge;
          if (result.status === 429) delay = 120_000;
          setState({ key, denied, message: denied ? 'Advanced analytics is included with Team and Custom.' :
            tooLarge ? 'This range exceeds the available exact analytics query limit. Choose a shorter range.' : statusMessage(result.status) });
          return;
        }
        const data = parseAdvancedAnalytics(result.body, project.id, window);
        setState(data ? { key, data } : { key, message: 'Analytics returned an invalid or out-of-scope response.' });
      } catch {
        if (!controller.signal.aborted) setState({ key, message: 'Analytics could not be loaded for this time range. Try again.' });
      } finally {
        pending = false;
        if (!controller.signal.aborted && !stopped) {
          due = Date.now() + delay;
          timer = setTimeout(update, delay);
        }
      }
    };
    document.addEventListener('visibilitychange', update);
    void update();
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', update);
    };
  }, [key, project.id, window, generation]);
  // Commercial plan inventory is advisory, including for approved Custom
  // agreements. Only a fresh scoped endpoint response establishes entitlement.
  return state?.key === key ? state : undefined;
}

export function OverviewAnalytics({ actor, project, window }: {
  actor: string;
  project: Pick<AnalyticsProject, 'id' | 'accountId' | 'role' | 'plan' | 'included'>;
  window: AnalyticsWindow;
}) {
  const [generation, refresh] = useState(0);
  const state = useAnalytics(actor, project, window, generation);
  if (state?.denied) return null;
  return <section className="space-y-4 min-w-0" aria-label="Advanced analytics">
    <div className="flex items-center justify-between">
      <h2 className="text-sm font-semibold">Advanced analytics · {window}</h2>
      <AnalyticsRefresh disabled={!state} onClick={() => refresh(n => n + 1)} />
    </div>
    {state?.data ? <AnalyticsReport snapshot={state.data} /> : state ?
      <p role="status" className={card}>{state.message}</p> :
      <div role="status" aria-label="Loading analytics" className="h-48 rounded-xl bg-zinc-800/40 motion-safe:animate-pulse" />}
  </section>;
}

function ProjectAnalytics({ inventory, project, onSelect, onRefresh }: {
  inventory: AnalyticsInventory; project: AnalyticsProject;
  onSelect: (id: string) => void; onRefresh: () => void;
}) {
  const [window, setWindow] = useState<AnalyticsWindow>('7d');
  const [generation, setGeneration] = useState(0);
  const state = useAnalytics(inventory.actor, project, window, generation);
  return <>
    <section className={`${card} space-y-4`} aria-labelledby="analytics-scope">
      <div>
        <h2 id="analytics-scope" className="text-sm font-semibold text-zinc-100">Production project</h2>
        <p className="text-xs text-zinc-400 mt-1">Select a real project in your workspace. Testing simulations and the local dashboard preview are excluded.</p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1 basis-64">
          <label className="block text-xs font-medium text-zinc-300 mb-1.5" htmlFor="analytics-project">Project</label>
          <select id="analytics-project" value={project.id} onChange={e => onSelect(e.target.value)}
            className="w-full min-w-0 rounded-lg bg-[#09090b] border border-zinc-800 text-zinc-100 px-3 py-2 text-sm">
            {inventory.projects.map(p => <option key={p.id} value={p.id}>{p.workspace} / {p.name}</option>)}
          </select>
        </div>
        <button type="button" className={button} onClick={onRefresh}>Refresh projects</button>
      </div>
      <div className="flex flex-wrap items-center gap-3 justify-between">
        <div role="group" aria-label="Analytics time range" className="flex flex-wrap items-center gap-1 bg-[#09090b] rounded-lg p-1 border border-zinc-800">
          {historyRanges(project.plan, project.retention).map(value => {
            const range = value as AnalyticsWindow;
            return <button type="button" key={range} aria-pressed={window === range} disabled={state?.denied === true}
              onClick={() => setWindow(range)} className={`px-3 py-2 rounded text-xs font-mono disabled:opacity-60 ${window === range ? 'bg-indigo-600 text-white' : 'text-zinc-300 hover:bg-zinc-900'}`}>{range}</button>;
          })}
        </div>
        <AnalyticsRefresh disabled={!state || state.denied} onClick={() => setGeneration(n => n + 1)} />
      </div>
    </section>
    {!state ? <p className={`${card} text-xs text-zinc-400`} role="status">Loading retained delivery analytics…</p> :
      state.data ? <AnalyticsReport snapshot={state.data} /> :
        <section className={`${card} space-y-2`} aria-label="Analytics availability">
          <p role="status" className="text-sm text-zinc-300">{state.message}</p>
          {state.denied ? <p className="text-xs text-zinc-400">Basic delivery diagnostics remain available on every plan.</p> :
            <button type="button" className={button} onClick={() => setGeneration(n => n + 1)}>Retry analytics</button>}
        </section>}
  </>;
}

export function AdvancedAnalyticsPage() {
  const [generation, setGeneration] = useState(0);
  const [selected, setSelected] = useState('');
  const inventory = useInventory(generation);
  // Discard cached identity and project when a user explicitly refreshes or a
  // browser tab returns to foreground. No analytics from a prior scope remains.
  const refresh = () => { setSelected(''); setGeneration(n => n + 1); };
  useEffect(() => {
    const visible = () => { if (document.visibilityState === 'visible') { setSelected(''); setGeneration(n => n + 1); } };
    document.addEventListener('visibilitychange', visible);
    return () => document.removeEventListener('visibilitychange', visible);
  }, []);
  const data = inventory?.data;
  const project = data?.projects.find(p => p.id === selected) ?? data?.projects[0];
  return <div className="hs-dashboard min-h-screen bg-[#09090b] text-zinc-100 font-sans">
    <header className="border-b border-zinc-800 bg-[#111113]">
      <div className="max-w-7xl mx-auto w-full px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-2">
        <a href="/dashboard" className="text-sm font-semibold text-zinc-100 hover:underline">Hookstride · Back to dashboard</a>
        <span className="text-xs font-mono text-emerald-400">Production</span>
      </div>
    </header>
    <main className="max-w-7xl mx-auto w-full px-4 sm:px-6 py-5 space-y-6" aria-labelledby="advanced-analytics-title">
      <div>
        <h1 id="advanced-analytics-title" className="text-lg sm:text-xl font-semibold">Advanced delivery analytics</h1>
        <p className="text-sm text-zinc-400 mt-1">Inspect measured delivery performance, retry activity and outcomes across retained production history.</p>
      </div>
      {!inventory ? <p className={`${card} text-xs text-zinc-400`} role="status">Loading production projects…</p> :
        inventory.message ? <section className={`${card} space-y-3`}><p role="alert" className="text-sm text-zinc-300">{inventory.message}</p><button type="button" className={button} onClick={refresh}>Retry projects</button></section> :
        data && project ? <ProjectAnalytics key={JSON.stringify([data.actor, project.id, project.accountId, project.role, project.plan, generation])}
          inventory={data} project={project} onSelect={setSelected} onRefresh={refresh} /> :
          <section className={`${card} space-y-3`}><p role="status" className="text-sm text-zinc-300">No accessible production projects to analyze.</p><button type="button" className={button} onClick={refresh}>Refresh projects</button></section>}
    </main>
  </div>;
}
