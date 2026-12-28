"use client";

import { useEffect, useState } from "react";
import { parseWorkspaceAllowance, type WorkspaceAllowance } from "@/lib/workspace-allowance";

const pollInterval = 5000;
type Receipt = {
  scope: string;
  allowance: WorkspaceAllowance | null;
  stale: boolean;
  denied: boolean;
  receivedAt: number;
};

/** Only the selected authenticated Production scope may observe its allowance.
 * This small request never restarts destination/history/analytics inventory. */
export function useWorkspaceAllowance(
  scope: string, project: string, workspace: string, baseline: WorkspaceAllowance | null | undefined,
  refreshVersion: number,
) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const supported = baseline?.workspace_allowance_observation_version === 1 || (receipt !== null && receipt.scope === scope);
  useEffect(() => {
    if (!scope || !project || !workspace || !supported) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    let stopped = false;
    let suspended = false;
    let denied = false;
    const initialAt = Date.now();
    const cancel = () => {
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
      controller?.abort();
      controller = undefined;
    };
    const read = async () => {
      if (stopped || suspended || denied || document.hidden || controller) return;
      const request = new AbortController();
      controller = request;
      try {
        const response = await fetch("/api/dashboard/allowance?" + new URLSearchParams({ project, workspace }), {
          cache: "no-store", credentials: "same-origin",
          signal: AbortSignal.any([request.signal, AbortSignal.timeout(6500)]),
        });
        if (stopped || request.signal.aborted) return;
        if ([401, 403, 404, 410].includes(response.status)) {
          denied = true;
          setReceipt({ scope, allowance: null, stale: false, denied: true, receivedAt:Date.now() });
          if (response.status === 401) window.location.replace("/login");
          return;
        }
        if (!response.ok) throw Error("Allowance unavailable");
        const body = await response.json();
        const allowance = parseWorkspaceAllowance(body?.allowance);
        if (body?.project !== project || body?.workspace !== workspace || body?.environment !== "production" ||
            allowance?.workspace_allowance_observation_version !== 1 ||
            typeof allowance.workspace_allowance_live !== "boolean" ||
        typeof allowance.workspace_allowance_observation_basis !== "string")
          throw Error("Invalid allowance scope");
        if (stopped || request.signal.aborted) return;
        setReceipt(previous => {
          const prior = previous?.scope === scope ? previous.allowance : null;
          // A failed Go read must not make the displayed usage move backwards
          // to an older source snapshot. Keep the last verified observation
          // only when the complete source contract and source-side counters
          // are unchanged; never carry it across a rollover/refund/plan change.
          const sameBasis = prior !== null && prior.workspace_allowance_observation_basis === allowance.workspace_allowance_observation_basis &&
            prior.effective_plan === allowance.effective_plan &&
            prior.allowance_window === allowance.allowance_window &&
            prior.event_quota === allowance.event_quota &&
            prior.events_remaining === allowance.events_remaining &&
            prior.flex_credits_remaining === allowance.flex_credits_remaining &&
            prior.workspace_go_events_reserved === allowance.workspace_go_events_reserved &&
            prior.workspace_events_accepted === allowance.workspace_events_accepted &&
            prior.workspace_go_events_reconciled === allowance.workspace_go_events_reconciled &&
            prior.workspace_monthly_events === allowance.workspace_monthly_events &&
            JSON.stringify(prior.team_periods?.map(p => [p.start,p.end,p.limit,p.remaining])) ===
              JSON.stringify(allowance.team_periods?.map(p => [p.start,p.end,p.limit,p.remaining]));
          const priorTime = Date.parse(prior?.workspace_go_usage_observed_at ?? "");
          const newTime = Date.parse(allowance.workspace_go_usage_observed_at ?? "");
          const retain = !allowance.workspace_allowance_live && prior && sameBasis &&
            Number.isFinite(priorTime) && (!Number.isFinite(newTime) || priorTime > newTime);
          return { scope, allowance: retain ? {...prior, workspace_allowance_live:false} : allowance,
            stale: !allowance.workspace_allowance_live, denied:false, receivedAt:Date.now() };
        });
      } catch {
        if (stopped || request.signal.aborted) return;
        setReceipt(previous => {
          const prior = previous?.scope === scope ? previous : null;
          const receivedAt = prior?.receivedAt ?? initialAt;
          const last = prior ? prior.allowance : baseline ?? null;
          return {
            scope, allowance: Date.now() - receivedAt <= 30_000 ? last : null,
            stale: true, denied: false, receivedAt,
          };
        });
      } finally {
        if (controller === request) {
          controller = undefined;
          if (!stopped && !suspended && !denied && !document.hidden) timer = setTimeout(read, pollInterval);
        }
      }
    };
    const visible = () => {
      if (document.hidden) cancel();
      else void read();
    };
    const pageHide = () => {
      suspended = true; cancel();
      // BFCache can otherwise restore a prior authenticated balance before
      // the browser has revalidated the current session.
      setReceipt({scope, allowance:null, stale:true, denied:false, receivedAt:0});
    };
    const pageShow = (event: PageTransitionEvent) => {
      if (event.persisted) {
        window.location.reload(); // Re-run the actual authenticated entry point.
        return;
      }
      suspended = false;
      if (!document.hidden) void read();
    };
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("pagehide", pageHide);
    window.addEventListener("pageshow", pageShow);
    void read();
    return () => {
      stopped = true; cancel();
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("pagehide", pageHide);
      window.removeEventListener("pageshow", pageShow);
    };
  }, [scope, project, workspace, supported, refreshVersion, baseline]);

  if (!scope || !supported) return { allowance: baseline, stale: !scope && supported };
  const latest = receipt?.scope === scope ? receipt : null;
  if (latest?.denied) return { allowance: null, stale: false };
  // Never let a slower broad dashboard response overwrite a fresh dedicated
  // observation. Before its first receipt only the scoped legacy read is used.
  return {
    allowance: latest ? latest.allowance : baseline,
    stale: latest?.stale ?? true,
  };
}


/** The retained Account/Workspace pages use a different dashboard shell.
 * Negotiate the same explicit allowance version with one scoped legacy read,
 * then share the bounded narrow poll. No local preview usage in Production.
 */
export function useInitialWorkspaceAllowance(scope: string, project: string) {
  const [snapshot, setSnapshot] = useState<{
    scope: string; allowance: WorkspaceAllowance | undefined; phase: "ready" | "unavailable";
  } | null>(null);
  useEffect(() => {
    if (!scope || !project) return;
    const controller = new AbortController();
    void fetch("/api/dashboard/live?" + new URLSearchParams({section:"billing",project}), {
      cache:"no-store", credentials:"same-origin",
      signal:AbortSignal.any([controller.signal, AbortSignal.timeout(6500)]),
    }).then(async response => {
      if (controller.signal.aborted) return;
      if (response.status === 401) window.location.replace("/login");
      if (!response.ok) throw Error();
      const body = await response.json();
      const allowance = parseWorkspaceAllowance(body?.allowance);
      if (!controller.signal.aborted) setSnapshot({scope, allowance, phase:allowance ? "ready" : "unavailable"});
    }).catch(() => {
      if (!controller.signal.aborted) setSnapshot({scope, allowance:undefined, phase:"unavailable"});
    });
    return () => controller.abort();
  }, [scope, project]);
  return snapshot?.scope === scope ? snapshot : {allowance:undefined, phase:"loading" as const};
}
