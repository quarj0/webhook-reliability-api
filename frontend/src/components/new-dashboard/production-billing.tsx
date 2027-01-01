"use client";

import { useCallback, useEffect, useState } from "react";
import { BillingManager } from "@/components/billing-manager";
import { useUsdCheckout } from "@/components/usd-sandbox-checkout";
import { billingProject, checkoutReference } from "@/lib/dashboard-billing-return";
import type { BillingResponse } from "@/lib/console-entities";
import { loadBillingAllowance } from "@/lib/workspace-allowance";
import { LiveDashboardContent } from "./live-dashboard-api";

function currency(value: unknown): value is string {
  return typeof value === "string" && /^[A-Z]{3}$/.test(value);
}

function validSnapshot(input: unknown): input is BillingResponse {
  if (!input || typeof input !== "object" || Array.isArray(input)) return false;
  const snapshot = input as BillingResponse;
  return !!snapshot.subscription && typeof snapshot.subscription.plan_code === "string" &&
    typeof snapshot.subscription.status === "string" && !!snapshot.plans &&
    typeof snapshot.plans === "object" && !Array.isArray(snapshot.plans) &&
    Object.values(snapshot.plans).every(plan => plan && currency(plan.currency) &&
      Number.isFinite(plan.amount_major) && plan.amount_major >= 0) &&
    Array.isArray(snapshot.records) &&
    snapshot.records.every(record => record && checkoutReference(record.reference) &&
      currency(record.currency) && typeof record.status === "string" &&
      Number.isSafeInteger(record.amount_minor) && record.amount_minor >= 0) &&
    (snapshot.refunds === undefined || Array.isArray(snapshot.refunds));
}

type ProductionProject = { id: string; name: string; role?: string };
type Snapshot = { projectId: string; data: BillingResponse; allowance: BillingResponse["workspace_allowance"] } | null;

export function ProductionBilling({ projectId, project, reference, returnMode, onDismissReturn, liveAllowance, allowanceStale }: {
  projectId: string;
  project?: ProductionProject;
  reference?: string;
  returnMode: boolean;
  onDismissReturn: () => void;
  liveAllowance?: BillingResponse["workspace_allowance"] | null;
  allowanceStale?: boolean;
}) {
  const [version, setVersion] = useState(0);
  const [snapshot, setSnapshot] = useState<Snapshot>(null);
  const [failedProject, setFailedProject] = useState<string | null>(null);
  const refresh = useCallback(() => setVersion(value => value + 1), []);
  const visibleProject = billingProject(projectId) !== null && project?.id === projectId;
  const owner = visibleProject && project?.role === "owner";
  const [loadedProject, setLoadedProject] = useState<string | null>(null);
  const usdCheckout = useUsdCheckout(owner && loadedProject === projectId ? "/api/control/projects/" + projectId + "/billing" : "");

  useEffect(() => {
    if (!owner) return;
    const controller = new AbortController();
    void fetch("/api/control/projects/" + projectId + "/billing", {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(7000)]),
      cache: "no-store",
    }).then(async response => {
      if (!response.ok) throw new Error();
      const data: unknown = await response.json();
      if (!validSnapshot(data)) throw new Error();
      // Only older billing contracts need a separate allowance read. Start it
      // lazily so an aborted or failed billing read cannot leave a rejected
      // promise unobserved, and cancel it when this project is unmounted.
      const allowance = await loadBillingAllowance(data, signal => fetch(
        "/api/dashboard/live?" + new URLSearchParams({ section: "billing", project: projectId }),
        { signal: AbortSignal.any([controller.signal, signal, AbortSignal.timeout(2500)]), cache: "no-store" },
      ));
      if (!controller.signal.aborted) {
        setSnapshot({ projectId, data, allowance });
        setLoadedProject(projectId);
        setFailedProject(null);
      }
    }).catch(() => {
      if (!controller.signal.aborted) {
        setSnapshot(null);
        setLoadedProject(null);
        setFailedProject(projectId);
      }
    });
    return () => controller.abort();
  }, [owner, projectId, version]);

  const data = snapshot?.projectId === projectId ? snapshot.data : null;
  return <section className="min-w-0 space-y-4 text-xs" aria-label="Workspace payments">
    {liveAllowance?.workspace_allowance_observation_version === 1 && allowanceStale && <p role="status">Usage is updating. The latest confirmed balance is shown.</p>}
    {returnMode && <div className="flex flex-wrap items-center gap-3">
      <p>Payment return{visibleProject ? " for " + project?.name : ""}.</p>
      <button type="button" className="text-indigo-300 underline" onClick={onDismissReturn}>Return to selected project</button>
    </div>}
    {!visibleProject ? <p role="status">Billing is unavailable for this project in your workspace. No payment was verified.</p>
      : !owner ? <>
        <p role="status">Only workspace owners can view payment history, make purchases, or manage renewals.</p>
        <LiveDashboardContent key={projectId} section="billing" projectId={projectId} account={null} memberships={[]} onNavigate={() => {}} workspaceAllowance={liveAllowance} />
      </> : failedProject === projectId ? <p role="status">
        Payment history and offers are temporarily unavailable. <button type="button" className="text-indigo-300 underline" onClick={refresh}>Retry</button>
      </p> : !data ? <p role="status">Loading payment history and offers…</p>
      : <BillingManager key={projectId + ":" + (reference ?? "")} projectId={projectId}
        initial={data} allowance={liveAllowance === null ? undefined : liveAllowance?.workspace_allowance_observation_version === 1 ? liveAllowance : snapshot?.allowance} onRefresh={refresh}
        usdCheckout={usdCheckout}
        reference={checkoutReference(reference) ?? undefined} />}
  </section>;
}
