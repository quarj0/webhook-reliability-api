'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchOverview, OperatorReportError } from './ops-api-client';
import type { AttentionItem } from './ops-overview-section';
import type { Tone } from './ops-primitives';
import type { OpsOverviewSnapshot, OpsView, PeriodDays } from './ops-types';

export interface OpsNavSection {
  group: string;
  items: Array<{ id: OpsView; label: string; badge: string; tone?: Tone }>;
}

export function useOpsState() {
  const [view,setView] = useState<OpsView>('overview');
  const [days,setDays] = useState<PeriodDays>(7);
  const [autoRefresh,setAutoRefresh] = useState(true);
  const [sidebarOpen,setSidebarOpen] = useState(false);
  const [snapshot,setSnapshot] = useState<OpsOverviewSnapshot|null>(null);
  const [refreshRevision,setRefreshRevision] = useState(0);
  const [status,setStatus] = useState<'loading'|'ready'|'unavailable'|'denied'>('loading');
  const pending = useRef<AbortController|null>(null);
  const refresh = useCallback(async (period: PeriodDays) => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    // Never display values from a different period or keep data after an access failure.
    setSnapshot(null); setStatus('loading'); setRefreshRevision(n=>n+1);
    try {
      const value = await fetchOverview(period, AbortSignal.any([controller.signal,AbortSignal.timeout(15000)]));
      if (pending.current === controller && !controller.signal.aborted) { setSnapshot(value); setStatus('ready'); }
    } catch (error) {
      if (pending.current !== controller || controller.signal.aborted) return;
      setSnapshot(null);
      setStatus(error instanceof OperatorReportError && error.accessDenied ? 'denied' : 'unavailable');
    }
  }, []);
  useEffect(() => { void refresh(days); return () => pending.current?.abort(); }, [days,refresh]);
  useEffect(() => {
    if (!autoRefresh || status === 'denied') return;
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') void refresh(days); },60_000);
    return () => window.clearInterval(timer);
  }, [autoRefresh,days,refresh,status]);
  const operations = snapshot?.operations ?? null;
  const verifiedAt = operations?.backup.verified_at;
  const backupAgeMin = verifiedAt ? Math.max(0,Math.round((Date.now()-Date.parse(verifiedAt))/60_000)) : null;
  const backupApproaching = backupAgeMin !== null && backupAgeMin >= 24*60;
  const attentionItems: AttentionItem[] = [];
  if (snapshot?.support.urgent) attentionItems.push({tone:'rose',tag:'Support',msg:`${snapshot.support.urgent} urgent open tickets`,target:'support',cta:'Open support'});
  if (snapshot?.billing.refunds_for_review) attentionItems.push({tone:'amber',tag:'Billing',msg:`${snapshot.billing.refunds_for_review} refunds flagged for review`,target:'billing',cta:'Billing'});
  if (operations && operations.backup.state !== 'verified') attentionItems.push({tone:'amber',tag:'Backup',msg:`Backup marker: ${operations.backup.state}`,target:'system',cta:'System'});
  if (operations && operations.service.state !== 'operational') attentionItems.push({tone:'amber',tag:'Service',msg:`Service status: ${operations.service.state}`,target:'system',cta:'System'});
  const changeDays = (period: PeriodDays) => { if(period===days){void refresh(period);return;} pending.current?.abort();setSnapshot(null);setStatus('loading');setDays(period); };
  const navItems:OpsNavSection[] = [
    {group:'Platform',items:[{id:'overview',label:'Overview',badge:snapshot?String(attentionItems.length):'—',tone:attentionItems.length?'amber':undefined},{id:'delivery',label:'Delivery & Polling',badge:'Partial'},{id:'workspaces',label:'Workspaces & Tenants',badge:'Legacy'}]},
    {group:'Revenue & Care',items:[{id:'billing',label:'Billing & Refunds',badge:snapshot?String(snapshot.billing.refunds_for_review):'—',tone:snapshot?.billing.refunds_for_review?'rose':undefined},{id:'support',label:'Support Inbox',badge:snapshot?String(snapshot.support.open):'Legacy'}]},
    {group:'Infrastructure',items:[{id:'incidents',label:'Incidents & Status',badge:'—'},{id:'audit',label:'Audit Log',badge:'Legacy'},{id:'system',label:'Service & Backups',badge:operations?.service.state==='operational'?'Live':'—'}]},
  ];
  return {view,setView,days,changeDays,autoRefresh,setAutoRefresh,sidebarOpen,setSidebarOpen,snapshot,status,refresh,operations,backupAgeMin,backupApproaching,attentionItems,navItems,refreshRevision};
}
