"use client";
import { DashboardDate, formatDashboardDate } from "./dashboard-date";

import toast from "react-hot-toast";
import { DashboardBillingPlans } from "@/components/new-dashboard/dashboard-billing-plans";
import { StatusPill } from "@/components/new-dashboard/ui-primitives";
import { UsdSandboxCheckout, useUsdCheckout } from "@/components/usd-sandbox-checkout";
import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  useDisplayCurrency,
} from "@/components/display-currency";
import { formatMoney, paymentHistoryDisplay } from "@/lib/display-currency";

import { useEffect, useRef, useState, useTransition } from "react";
import { parseNotificationCredits } from "@/lib/notification-credits";
import Link from "next/link";
import type { Usage } from "@/lib/types";
import type { BillingResponse } from "@/lib/console-entities";
import { paystackDestination } from "@/lib/usd-checkout";
import { formatAllowanceCountdown, nextUtcMonth } from "@/lib/workspace-allowance";
import { isUnresolvedPayment, paymentStatusLabel, paymentReturnMessage, isFinalVerification, verifyReturnedPayment } from "@/lib/payment-status";

const featureLabels = {
  signed_delivery: "Signed webhook delivery",
  automatic_retries: "Automatic retries",
  manual_replay: "Manual replay",
  delivery_logs: "Delivery logs",
  email_alerts: "Email alerts",
  team_invitations: "Team invitations and roles",
  automatic_replay: "Automatic replay",
  automatic_renewal: "Optional automatic renewal",
  advanced_routing: "Advanced routing",
  payload_transformations: "Payload transformations",
  slack_alerts: "Slack alerts",
  paid_notification_credits: "Notification credit purchases",
  custom_webhook_alerts: "Custom webhook alerts",
  bulk_replay: "Bulk replay",
  advanced_recovery: "Advanced delivery recovery",
  advanced_analytics: "30-day delivery analytics",
};

const title = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
const money = (currency: string, minor: number) =>
  currency +
  " " +
  (minor / 100).toLocaleString("en-GB", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

type BillingManagerProps = {
  projectId: string;
  initial: BillingResponse;
  allowance?: Usage["allowance"];
  reference?: string;
  projectLabel?: string;
  onRefresh: () => void;
};

export function BillingManager(props: BillingManagerProps) {
  return (
    <DisplayCurrencyProvider>
      <BillingManagerContent {...props} />
    </DisplayCurrencyProvider>
  );
}

function BillingManagerContent({
  projectId,
  initial,
  allowance,
  reference,
  projectLabel,
  onRefresh,
}: BillingManagerProps) {
  const { currency, rates } = useDisplayCurrency();
  const paymentHistory = initial.records.map((record) => ({
    record,
    display: paymentHistoryDisplay(record.amount_minor, record.currency, currency, rates),
  }));
  const hasConvertedPayments = paymentHistory.some(({ display }) => display.estimated);
  const [busy, setBusy] = useState(false);
  const [quoteStale, setQuoteStale] = useState(false);
  const quoteVerified = initial.plan_quote_verification === true;
  const [optIn, setOptIn] = useState(false);
  const [selectedBundles, setSelectedBundles] = useState(1);
  const checkoutPending = useRef(false);
  const advertisedMax = initial.flex_max_bundles_per_checkout;
  const flexMax = quoteVerified && typeof advertisedMax === "number" &&
    Number.isSafeInteger(advertisedMax) && advertisedMax > 1 && advertisedMax <= 20
    ? advertisedMax : 1;
  const flexBundles = selectedBundles <= flexMax ? selectedBundles : 1;
  const paidCheckoutPending = useRef(false);
  const [paidCheckoutUnknown, setPaidCheckoutUnknown] = useState(false);
  const notificationCredits = parseNotificationCredits(initial.notification_credits);

  const checkoutReturnKey = "hookstride:billing:checkout:" + projectId;
  useEffect(() => {
    const refreshAfterCheckout = () => {
      if (sessionStorage.getItem(checkoutReturnKey) === "1") {
        sessionStorage.removeItem(checkoutReturnKey);
        checkoutPending.current = false;
        setBusy(false);
        onRefresh();
      }
    };
    window.addEventListener("pageshow", refreshAfterCheckout);
    refreshAfterCheckout();
    return () => window.removeEventListener("pageshow", refreshAfterCheckout);
  }, [checkoutReturnKey, onRefresh]);
  const base = "/api/control/projects/" + projectId + "/billing";
  const usdCheckout = useUsdCheckout(base);
  const planCode = initial.subscription.plan_code;
  const credits = initial.subscription.flex_credits;
  const subscription = initial.subscription;
  const workspaceTeam = initial.workspace_team_change;
  const activeTeam = workspaceTeam?.active ?? (allowance?.effective_plan === "team");
  const teamPaidUntil = workspaceTeam?.paid_until
    ? formatDashboardDate(workspaceTeam.paid_until)
    : null;
  const nextWorkspacePlan = workspaceTeam?.next_plan === "flex" ? "Flex" : "Free";
  const workspaceRenewalPanel = workspaceTeam?.active || workspaceTeam?.renewal_configured;
  const renewalPending = subscription.renewal_pending === true;
  const renewalEnabled = subscription.auto_renew === true;
  const consentPending = subscription.renewal_consent_pending === true;
  const canOptIn = subscription.auto_renew_available === true && !renewalPending && !consentPending;
  const prepaid = allowance?.allowance_window === "prepaid_period";
  const calendarAllowance = allowance?.allowance_type === "monthly" &&
    (allowance.allowance_window === "calendar_month" ||
      (!allowance.allowance_window && allowance.effective_plan === "free"));
  const [clock, setClock] = useState<{ now: number; monthEnd: number } | null>(null);
  useEffect(() => {
    if (!calendarAllowance && !prepaid) return;
    const update = () => {
      const now = Date.now();
      setClock(previous => ({ now, monthEnd: previous?.monthEnd ?? nextUtcMonth(now) }));
    };
    update();
    const interval = window.setInterval(update, 15_000);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", update);
    };
  }, [calendarAllowance, prepaid]);
  // A countdown never grants units. At a calendar boundary, refresh the
  // authoritative balance once rather than displaying a fabricated reset.
  useEffect(() => {
    if (!calendarAllowance || !clock || clock.now < clock.monthEnd) return;
    const timer=window.setTimeout(()=>{
      onRefresh();
      setClock(previous => previous && ({ ...previous, monthEnd: nextUtcMonth(previous.now) }));
    },0);
    return ()=>window.clearTimeout(timer);
  }, [calendarAllowance, clock, onRefresh]);

  async function act(endpoint: string, data: Record<string, string | boolean | number>) {
    const response = await fetch(base + endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
      signal: AbortSignal.timeout(20000),
    });
    const parsed = (await response.json()) as {
      detail?: string;
      status?: string;
      authorization_url?: string;
    };
    if (endpoint.endsWith("checkout") && response.status === 409) {
      setQuoteStale(true);
      throw new Error("Plan quote changed. Reload billing and confirm the updated price.");
    }
    if (!response.ok)
      throw new Error(parsed.detail || "Billing operation failed.");
    return parsed;
  }
  async function checkout(plan: string) {
    if (usdCheckout.state !== "legacy" || busy || checkoutPending.current || renewalPending || quoteStale || !quoteVerified || paidCheckoutUnknown) return;
    if (plan === "team" && !activeTeam && planCode === "flex" && initial.subscription.flex_credits > 0) return;
    if (activeTeam && (plan === "team" || plan === "flex")) return;
    const offer = initial.plans[plan];
    if (!offer) return;
    const renew = plan === "team" && canOptIn && optIn;
    const isFlex = plan === "flex";
    const quantity = isFlex ? flexBundles : 1;
    const totalMinor = Math.round(offer.amount_major * 100) * quantity;
    const credits = offer.credits_per_purchase * quantity;
    const exact = formatMoney(offer.currency, totalMinor / 100);
    const purchase = isFlex
      ? " for " + credits.toLocaleString("en-GB") + " prepaid event credits."
      : ".";
    if (!window.confirm(
      "Continue to Paystack? The charge is " + exact + purchase +
      (renew
        ? " By opting in, you authorize " + exact + " every 30 days on an eligible reusable card until cancelled. You can cancel future renewals in Billing."
        : isFlex ? " This is a one-time payment." : " This purchase does not enroll a new automatic renewal.") +
      " Your bank may apply its own exchange rate and fees.",
    )) return;
    checkoutPending.current = true;
    setBusy(true);

    try {
      const reply = await act(isFlex && flexMax > 1 ? "/flex-checkout" : "/checkout", {
        plan_code: plan,
        auto_renew: renew,
        expected_plan_amount_minor: totalMinor,
        expected_plan_currency: offer.currency,
        ...(isFlex && flexMax > 1 ? {
          flex_bundles: quantity,
          expected_flex_credits: credits,
        } : {}),
      });
      if (!reply.authorization_url)
        throw new Error("Checkout URL unavailable.");
      const destination = paystackDestination(reply);
      if (!destination) throw new Error("Unexpected payment destination.");
      try { sessionStorage.setItem(checkoutReturnKey, "1"); } catch { /* The provider still returns through the signed billing route. */ }
      window.location.assign(destination);
    } catch (e) {
      toast.error((e as Error).message);
      checkoutPending.current = false;
      setBusy(false);
    }
  }
  async function buyNotificationCredits() {
    const offer = notificationCredits?.offer;
    if (!offer || busy || paidCheckoutPending.current || paidCheckoutUnknown) return;
    if (!window.confirm("Buy " + offer.quantity.toLocaleString() + " notification credits for " +
      formatMoney(offer.currency, offer.amount_minor / 100) + "? This is a one-time purchase, not an event plan or automatic renewal.")) return;
    paidCheckoutPending.current = true;
    setBusy(true);
    try {
      const response = await fetch(base + "/checkout", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_code: "notification_credits", expected_quantity: offer.quantity, expected_amount_minor: offer.amount_minor }),
        signal: AbortSignal.timeout(20000),
      });
      if (response.status === 409) {
        toast.error("Quote changed. Refresh billing before purchasing.");
        onRefresh();
        paidCheckoutPending.current = false;
        setBusy(false);
        return;
      }
      const result: unknown = await response.json();
      const destination = response.ok ? paystackDestination(result) : null;
      if (!destination) throw new Error("unconfirmed");
      try { sessionStorage.setItem(checkoutReturnKey, "1"); } catch { /* Safe provider return remains available. */ }
      window.location.assign(destination);
    } catch {
      setPaidCheckoutUnknown(true);
      toast.error("Checkout not confirmed. Check billing history before trying again.");
      setBusy(false);
      // The checkout may exist; keep the ref locked until a new page reconciles it.
    }
    // On success, navigation is asynchronous. Do not unlock before unload.
  }

  async function cancelRenewal() {
    if (busy || !window.confirm("Turn off future automatic renewals? Your paid access remains valid. A payment already in progress may still complete.")) return;
    setBusy(true);
    try {
      const response = await fetch(base + "/renewal", { method: "DELETE" });
      const result = await response.json() as { detail?: string };
      if (!response.ok) throw new Error(result.detail || "Unable to cancel renewal.");
      setOptIn(false);
      toast.success("Automatic renewal turned off.");
      onRefresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function stopWorkspaceTeamRenewal() {
    if (busy || !workspaceTeam?.renewal_configured) return;
    const access = teamPaidUntil
      ? " Team access remains paid through " + teamPaidUntil + " UTC."
      : " This does not end existing paid access.";
    if (!window.confirm("Turn off future Team renewals for all projects in this workspace?" +
      access + " Flex credits stay intact. A payment already in progress may still complete.")) return;
    setBusy(true);
    try {
      const response = await fetch(base + "/workspace-team-renewal", { method: "DELETE" });
      const result = await response.json() as { detail?: string; renewal_configured?: boolean; payment_pending?: boolean };
      if (!response.ok || result.renewal_configured !== false)
        throw new Error(result.detail || "Unable to confirm the workspace renewal change.");
      setOptIn(false);
      toast.success(result.payment_pending ? "Renewals turned off. A payment is still awaiting verification." : "Workspace Team renewals turned off.");
      onRefresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const [returnResult, setReturnResult] = useState<{ reference: string; status: string } | null>(null);
  const [refreshPending, startRefresh] = useTransition();
  const returnedRecord = initial.records.find((record) => record.reference === reference);
  const recordFinal = isFinalVerification(returnedRecord?.status);
  const hasReturnedRecord = !!returnedRecord;
  useEffect(() => {
    if (!reference || !hasReturnedRecord || recordFinal) return;
    const controller = new AbortController();
    // Retry only verification of the same reference, never payment initiation.
    void verifyReturnedPayment(async (signal) => {
      const response = await fetch(base + "/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reference }),
        signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
      });
      if (!response.ok) {
        return { status: "unverified", retry: response.status === 429 || response.status >= 500 };
      }
      const reply = await response.json() as { status?: unknown };
      return { status: typeof reply.status === "string" ? reply.status : "unverified", retry: true };
    }, controller.signal, status => {
      setReturnResult({ reference, status });
      onRefresh();
    });
    return () => controller.abort();
  }, [base, reference, hasReturnedRecord, recordFinal, onRefresh]);

  const unresolved = initial.records.some((record) => isUnresolvedPayment(record.status));
  useEffect(() => {
    if (!unresolved || refreshPending) return;
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible") startRefresh(() => onRefresh());
    }, 15000 + Math.floor(Math.random() * 5000));
    return () => window.clearInterval(interval);
  }, [unresolved, refreshPending, onRefresh, startRefresh]);

  const returnedStatus = recordFinal ? returnedRecord?.status :
    (returnResult && returnResult.reference === reference ? returnResult.status : returnedRecord?.status);
  const returnMessage = paymentReturnMessage(returnedStatus);
  return (
    <div className="min-w-0 space-y-6" data-testid="dashboard-billing">
      {reference && (
        <section className="p-4 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-2" aria-labelledby="return-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="return-heading" className="font-semibold text-zinc-100">Returned from Paystack</h2>
            </div>
          </div>
          <div className="workspace-actions">
            <p role="status">{returnMessage}</p>
            <span className="text-zinc-400 break-all">Reference: {reference}</span>
          </div>
        </section>
      )}
      <DashboardBillingPlans
        snapshot={initial}
        allowance={allowance}
        features={featureLabels}
        flexMax={flexMax}
        flexBundles={flexBundles}
        onSelectBundles={setSelectedBundles}
        checkoutMode={usdCheckout.state}
        sandboxOffers={usdCheckout.state === "sandbox" ? usdCheckout.offers : undefined}
        sandboxCheckout={usdCheckout.state === "sandbox" ? <UsdSandboxCheckout
          key={projectId}
          base={base}
          offers={usdCheckout.offers}
          activeTeam={activeTeam}
          flexCreditsRemain={planCode === "flex" && credits > 0}
          blocked={busy || renewalPending || paidCheckoutUnknown}
          checkoutReturnKey={checkoutReturnKey}
        /> : null}
        checkoutBlocked={!quoteVerified || quoteStale || renewalPending || paidCheckoutUnknown}
        activeTeam={activeTeam}
        busy={busy}
        needsFlexFirst={planCode === "flex" && credits > 0}
        onCheckout={plan => void checkout(plan)}
        teamAction={canOptIn && !renewalEnabled && initial.plans.team ? (
          <label className="flex items-start gap-2 text-xs text-zinc-400">
            <input type="checkbox" checked={optIn} disabled={busy} onChange={event => setOptIn(event.target.checked)} />
            <span>Automatically renew every 30 days (optional). {formatMoney(initial.plans.team.currency, initial.plans.team.amount_major)} per renewal with an eligible card. Cancel anytime in Billing.</span>
          </label>
        ) : null}
        priceTools={<div className="billing-display-settings">
          <CurrencyControls />
          <CurrencySettlementNote className="billing-currency-note" />
        </div>}
        providerNotice={<>
          {usdCheckout.state === "checking" && <p role="status">Checking checkout availability…</p>}
          {usdCheckout.state === "unavailable" && <p role="status">Checkout availability could not be verified. Reload billing to retry.</p>}
          {usdCheckout.state === "legacy" && (!quoteVerified || quoteStale) && <p role="status" className="text-zinc-400">
            The current price has not been verified. No payment can start. <button type="button" className="text-indigo-300 underline" onClick={() => window.location.reload()}>Reload billing</button>
          </p>}
          {renewalPending && <p role="status" className="text-zinc-400">A renewal is awaiting verification. New checkout is temporarily unavailable.</p>}
        </>}
        terms={<p className="text-zinc-400">
          By continuing, you agree to the <Link href="/billing-policy" className="underline">Billing and Refund Policy</Link>
          {" "}and <Link href="/terms" className="underline">Terms of Service</Link>.
        </p>}
      />
      <section className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden min-w-0" aria-labelledby="history-heading">
        <div className="p-4 border-b border-zinc-800/90">
          <h2 id="history-heading" className="text-sm font-semibold text-zinc-100">Prepaid &amp; Subscription Payment History</h2>
          <p className="text-xs text-zinc-400 mt-0.5">Prepaid and fixed-period billing with zero postpaid overage fees.</p>
          <p className="text-xs text-zinc-400">Payment attempts for {projectLabel || "this project"}.</p>
          {hasConvertedPayments && <p className="text-xs text-zinc-400">Converted amounts use current rates. Select GHS to see settlement amounts.</p>}
        </div>
        {paymentHistory.length ? <div className="overflow-x-auto" role="region" aria-label="Payment history table" tabIndex={0}>
          <table className="w-full text-left border-collapse">
            <thead><tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-400 bg-[#0c0c0e]">
              <th scope="col" className="py-2.5 px-4">Date</th>
              <th scope="col" className="py-2.5 px-4">Description</th>
              <th scope="col" className="py-2.5 px-4">Reference</th>
              <th scope="col" className="py-2.5 px-4">Amount</th>
              <th scope="col" className="py-2.5 px-4 text-right">Status</th>
            </tr></thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {paymentHistory.map(({ record: item, display }) => (
                <tr key={item.reference}>
                  <td className="py-3 px-4 font-mono text-zinc-400 whitespace-nowrap"><DashboardDate value={item.created_at}/></td>
                  <td className="py-3 px-4 text-zinc-200">{title(item.plan_code.replaceAll("_", " "))}</td>
                  <td className="py-3 px-4 font-mono text-[11px] text-zinc-400"><code>{item.reference}</code></td>
                  <td className="py-3 px-4 font-mono text-zinc-100 whitespace-nowrap">{display.label}</td>
                  <td className="py-3 px-4 text-right"><StatusPill status={paymentStatusLabel(item.status)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div> : <p className="py-10 px-4 text-center text-xs text-zinc-400">No payments recorded for this project.</p>}
      </section>
      <div className="space-y-6 min-w-0">
        {(initial.refunds ?? []).length > 0 && (
          <section className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden" aria-labelledby="refund-heading">
            <div className="p-4 border-b border-zinc-800/90">
              <h2 id="refund-heading" className="text-sm font-semibold text-zinc-100">Refund history</h2>
              <p className="text-xs text-zinc-400 mt-0.5">Provider-confirmed refunds for this project.</p>
            </div>
            <div className="overflow-x-auto" role="region" aria-label="Refund history" tabIndex={0}>
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                    <th className="py-2.5 px-4">Date</th>
                    <th className="py-2.5 px-4">Payment</th>
                    <th className="py-2.5 px-4">Amount</th>
                    <th className="py-2.5 px-4">Status</th>
                    <th className="py-2.5 px-4 text-right">Billing access</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800/70 text-xs">
                  {(initial.refunds ?? []).map((refund) => (
                    <tr key={refund.id}>
                      <td className="py-3 px-4 font-mono text-zinc-400 whitespace-nowrap">
                        {new Date(refund.updated_at).toLocaleDateString("en-GB", {
                          day: "numeric",
                          month: "short",
                          year: "numeric",
                        })}
                      </td>
                      <td className="py-3 px-4 font-mono text-[11px] text-zinc-400"><code>{refund.payment_reference}</code></td>
                      <td className="py-3 px-4 font-mono text-zinc-100 whitespace-nowrap">{money(refund.currency, refund.amount_minor)}</td>
                      <td className="py-3 px-4 text-zinc-200">{title(refund.status.replace("-", " "))}</td>
                      <td className="py-3 px-4 text-right text-zinc-300">
                        {refund.requires_review
                          ? "Under review"
                          : refund.entitlement_adjusted
                            ? "Adjusted"
                            : refund.status === "processed"
                              ? "No change"
                              : "Pending"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
        <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-labelledby="workspace-allowance-heading">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 id="workspace-allowance-heading" className="text-sm font-semibold text-zinc-100">Workspace allowance</h2>
            {allowance && <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-mono">{title(allowance.effective_plan)}</span>}
          </div>
          {allowance ? (
            <>
              {allowance.allowance_type === "monthly" && (
                <>
                  <p className="text-xs text-zinc-300">
                    <strong className="font-mono text-base text-zinc-100">{allowance.events_remaining != null
                      ? allowance.events_remaining.toLocaleString()
                      : allowance.event_quota === null ? "Unlimited" : "Balance unavailable"}</strong>
                    {allowance.events_remaining != null && (
                      <> {allowance.event_quota != null && <>of {allowance.event_quota.toLocaleString()} </>}events remaining</>
                    )}
                  </p>
                  {allowance.event_quota != null && allowance.event_quota > 0 && allowance.events_remaining != null && (
                    <div className="h-1.5 rounded-full bg-zinc-800 overflow-hidden" role="meter" aria-label="Events remaining" aria-valuemin={0} aria-valuemax={allowance.event_quota} aria-valuenow={Math.min(allowance.events_remaining, allowance.event_quota)}>
                      <div className="h-full bg-indigo-500 rounded-full" style={{ width: Math.min(100, Math.round((Math.min(allowance.events_remaining, allowance.event_quota) / allowance.event_quota) * 100)) + "%" }} />
                    </div>
                  )}
                  {calendarAllowance && clock && (
                    <p className="text-xs text-zinc-400" title={formatDashboardDate(new Date(clock.monthEnd).toISOString())}>
                      Resets {formatAllowanceCountdown(clock.monthEnd, clock.now)}
                    </p>
                  )}
                  {prepaid && (
                    <div className="space-y-1">
                      {(allowance.team_periods ?? []).map((period, index) => (
                        <p className="text-xs text-zinc-400" key={period.start + ":" + index}>
                          {period.remaining == null ? "Unlimited" : period.remaining.toLocaleString() + " remaining"} ·{" "}
                          {clock ? (
                            <span title={formatDashboardDate(period.end)}>
                              {Date.parse(period.end) <= clock.now
                                ? "Period ended"
                                : "Period ends " + formatAllowanceCountdown(Date.parse(period.end), clock.now)}
                            </span>
                          ) : "Paid period"}
                        </p>
                      ))}
                    </div>
                  )}
                </>
              )}
              {allowance.flex_credits_remaining != null && (
                <p className="text-xs text-zinc-300"><strong className="font-mono text-zinc-100">{allowance.flex_credits_remaining.toLocaleString()}</strong> Flex credits remaining</p>
              )}
              {(allowance.workspace_go_events_reserved ?? 0) > 0 && (
                <p className="text-xs text-zinc-400">{allowance.workspace_go_events_reserved!.toLocaleString()} events of processing capacity allocated to Go. This is not an extra charge or a count of delivered events.</p>
              )}
            </>
          ) : <p className="text-xs text-zinc-400">Workspace allowance is unavailable. Check the project overview.</p>}
        </section>
        {workspaceTeam && workspaceRenewalPanel && (
          <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-labelledby="workspace-team-renewal-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <h2 id="workspace-team-renewal-heading" className="text-sm font-semibold text-zinc-100">Workspace Team renewal</h2>
                <p className="text-xs text-zinc-300" role="status">{workspaceTeam.renewal_configured ? "On or awaiting verification" : "Off"}</p>
                {teamPaidUntil && <p className="text-xs text-zinc-400">Team access is paid through {teamPaidUntil} UTC.</p>}
                {teamPaidUntil && !workspaceTeam.renewal_configured && !workspaceTeam.payment_pending && (
                  <p className="text-xs text-zinc-400">All projects in this workspace switch to {nextWorkspacePlan} after this period.</p>
                )}
                {workspaceTeam.payment_pending && (
                  <p className="text-xs text-zinc-400">A Team payment is still awaiting verification and may extend access.</p>
                )}
                {workspaceTeam.active && !teamPaidUntil && (
                  <p className="text-xs text-zinc-400">This workspace has Team access without a scheduled end date.</p>
                )}
              </div>
              {workspaceTeam.renewal_configured && (
                <button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 bg-zinc-900 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50" disabled={busy}
                  onClick={() => void stopWorkspaceTeamRenewal()}>
                  {teamPaidUntil && !workspaceTeam.payment_pending
                    ? "Switch to " + nextWorkspacePlan + " at period end" : "Turn off workspace Team renewals"}
                </button>
              )}
            </div>
          </section>
        )}
        {!workspaceRenewalPanel && (planCode === "team" || renewalEnabled || consentPending || renewalPending) && (
          <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-labelledby="renewal-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <h2 id="renewal-heading" className="text-sm font-semibold text-zinc-100">Automatic renewal</h2>
                <p className="text-xs text-zinc-300" role="status">{renewalEnabled ? "On" : consentPending ? "Awaiting checkout verification" : "Off"}</p>
                {renewalPending && <p className="text-xs text-zinc-400" role="status">A renewal payment is awaiting verification. New checkout is temporarily unavailable.</p>}
                {renewalEnabled && subscription.current_period_end && (
                  <p className="text-xs text-zinc-400">Next renewal is due at the end of prepaid access: <DashboardDate value={subscription.current_period_end}/>.</p>
                )}
                {!renewalEnabled && !consentPending && !renewalPending && (
                  <p className="text-xs text-zinc-400">{subscription.auto_renew_available
                    ? "Renew manually or opt in with an eligible card at your next Team checkout."
                    : "You can renew Team manually."}</p>
                )}
              </div>
              {(renewalEnabled || consentPending) && (
                <button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 bg-zinc-900 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50" disabled={busy} onClick={() => void cancelRenewal()}>
                  Turn off automatic renewal
                </button>
              )}
            </div>
          </section>
        )}
        {notificationCredits && (notificationCredits.paid_admission_available || notificationCredits.balance > 0) && (
          <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-labelledby="notification-credit-heading">
            <div>
              <h2 id="notification-credit-heading" className="text-sm font-semibold text-zinc-100">Notification credits</h2>
              <p className="text-xs text-zinc-400 mt-0.5">Separate workspace balance for opted-in extra notifications. Event credits and plan renewals are unaffected.</p>
            </div>
            <p className="text-xs text-zinc-300"><strong className="font-mono text-zinc-100">{notificationCredits.balance.toLocaleString()}</strong> credits available</p>
            {notificationCredits.offer && <div>
              <button className="px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white disabled:opacity-50" disabled={busy || paidCheckoutUnknown} onClick={() => void buyNotificationCredits()}>
                Buy {notificationCredits.offer.quantity.toLocaleString()} credits · {formatMoney(notificationCredits.offer.currency, notificationCredits.offer.amount_minor / 100)}
              </button>
            </div>}
            {paidCheckoutUnknown && <p role="alert" className="text-xs text-rose-300">Checkout unconfirmed. Review payment history and refresh before attempting another purchase.</p>}
            <Link href="/dashboard?mode=production&section=alerts" className="text-xs text-indigo-300 underline">Manage paid alert preferences</Link>
          </section>
        )}
      </div>
    </div>
  );
}
