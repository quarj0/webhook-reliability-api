"use client";
import { DashboardDate, formatDashboardDate } from "./dashboard-date";

import toast from "react-hot-toast";
import { DashboardBillingPlans } from "@/components/new-dashboard/dashboard-billing-plans";
import { CustomPlan } from "./new-dashboard/custom-plan";
import { StatusPill } from "@/components/new-dashboard/ui-primitives";
import { useSandboxCheckout, useUsdCheckout } from "@/components/usd-sandbox-checkout";
import {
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
import { nextUtcMonth } from "@/lib/workspace-allowance";
import { parseWorkspaceDowngrade, type WorkspaceDowngrade } from "@/lib/workspace-downgrade";
import { isUnresolvedPayment, paymentStatusLabel, paymentReturnMessage, isFinalVerification, verifyReturnedPayment } from "@/lib/payment-status";

const featureLabels = {
  signed_delivery: "Signed webhook delivery",
  automatic_retries: "Automatic retries",
  manual_replay: "Manual replay",
  delivery_logs: "Delivery logs",
  email_alerts: "Email alerts",
  local_forwarding: "Local forwarding",
  portal_domain_addon: "Optional portal domain · USD 5/year",
  custom_portal_domain: "One custom portal domain",
  team_invitations: "Team invitations and roles",
  automatic_replay: "Automatic replay",
  automatic_renewal: "Optional automatic renewal",
  advanced_routing: "Advanced routing",
  customer_portal: "White-label customer portal",
  mtls: "Mutual TLS",
  scheduled_replay: "Scheduled replay",
  audit_export: "Audit log exports",
  saml_sso: "SAML single sign-on",
  priority_support: "Priority support",
  payload_transformations: "Payload transformations",
  slack_alerts: "Slack alerts",
  paid_notification_credits: "Notification credit purchases",
  custom_webhook_alerts: "Custom webhook alerts",
  bulk_replay: "Bulk replay",
  advanced_recovery: "Advanced delivery recovery",
  advanced_analytics: "Advanced delivery analytics",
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
  onRefresh: () => void;
  usdCheckout: ReturnType<typeof useUsdCheckout>;
};

type Payment = BillingResponse["records"][number];

function originalUsd(item: Payment) {
  if (item.currency === "USD" || item.amount_minor === 0) return item.amount_minor;
  const amount = item.list_amount_minor;
  return item.list_currency === "USD" && typeof amount === "number" &&
    Number.isSafeInteger(amount) && amount > 0 ? amount : null;
}

function HistoryAmount({item}: {item: Payment}) {
  const {rates, loaded} = useDisplayCurrency();
  const original = originalUsd(item);
  if (original !== null) return money("USD", original);
  if (item.currency !== "GHS" || (loaded && !rates)) return "USD unavailable";
  if (!rates) return <span className="inline-block h-3 w-16 rounded bg-zinc-800 motion-safe:animate-pulse" aria-label="Loading USD amount"/>;
  return <span title="Estimated using the current exchange rate">{paymentHistoryDisplay(item.amount_minor, "GHS", "USD", rates).label}</span>;
}

export function BillingManager(props: BillingManagerProps) {
  return (
    <DisplayCurrencyProvider requireRates={props.initial.records.some(item => item.currency === "GHS" && originalUsd(item) === null)}>
      <BillingManagerContent {...props} />
    </DisplayCurrencyProvider>
  );
}

function BillingManagerContent({
  projectId,
  initial,
  allowance,
  reference,
  onRefresh,
  usdCheckout: checkoutCapability,
}: BillingManagerProps) {
  // A missing quote endpoint cannot switch a USD workspace back to a
  // historical settlement price or enable a mismatched checkout.
  const usdCheckout = initial.usd_list_catalog !== undefined && checkoutCapability.state === "legacy"
    ? { state: "unavailable" as const } : checkoutCapability;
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
  const planCode = initial.subscription.plan_code;
  const credits = initial.subscription.flex_credits;
  const subscription = initial.subscription;
  const workspaceTeam = initial.workspace_team_change;
  const activeTeam = workspaceTeam?.active ?? (allowance?.effective_plan === "team");
  const teamPaidUntil = workspaceTeam?.paid_until
    ? formatDashboardDate(workspaceTeam.paid_until)
    : null;
  const effectivePlan = initial.commercial_plan ?? allowance?.effective_plan ?? planCode;
  const parsedDowngrade = parseWorkspaceDowngrade(initial.workspace_downgrade);
  const serverDowngrade = parsedDowngrade?.current_plan === effectivePlan ? parsedDowngrade : null;
  const [confirmedDowngrade, setConfirmedDowngrade] = useState<{projectId:string; receipt:WorkspaceDowngrade} | null>(null);
  const downgrade = serverDowngrade?.state === "available" &&
    confirmedDowngrade?.projectId === projectId && confirmedDowngrade.receipt.paid_until &&
    serverDowngrade.paid_until &&
    Date.parse(confirmedDowngrade.receipt.paid_until) === Date.parse(serverDowngrade.paid_until)
    ? confirmedDowngrade.receipt : serverDowngrade;
  const renewalConfigured = workspaceTeam?.renewal_configured === true && downgrade?.state !== "nonrenewing";
  const workspaceRenewalStatus = !renewalConfigured ? "Off" :
    workspaceTeam?.renewal_enabled === true ? "On" :
    workspaceTeam?.renewal_consent_pending === true ? "Awaiting verification" : "On or awaiting verification";
  const [renewalEnableOpen, setRenewalEnableOpen] = useState(false);
  const [renewalConsent, setRenewalConsent] = useState(false);
  const renewalPending = subscription.renewal_pending === true;
  const sandbox = useSandboxCheckout({
    base, offers: usdCheckout.state === "sandbox" ? usdCheckout.offers : [],
    activeTeam, flexCreditsRemain: planCode === "flex" && credits > 0,
    blocked: busy || renewalPending || paidCheckoutUnknown, checkoutReturnKey,
  });
  const renewalEnabled = subscription.auto_renew === true;
  const consentPending = subscription.renewal_consent_pending === true;
  const canOptIn = subscription.auto_renew_available === true && !renewalPending && !consentPending;
  const showTeamControls = effectivePlan !== "custom" || renewalConfigured || renewalEnabled || consentPending || renewalPending;
  const workspaceRenewalPanel = workspaceTeam?.renewal_price_changed || workspaceTeam?.active || renewalConfigured ||
    downgrade?.state === "reconciliation_pending" ||
    (workspaceTeam && effectivePlan === "free" && canOptIn);
  const canEnableAtCheckout = usdCheckout.state === "legacy" && canOptIn && !activeTeam &&
    effectivePlan === "free" && Boolean(initial.plans.team) && quoteVerified && !quoteStale &&
    !workspaceTeam?.payment_pending && !paidCheckoutUnknown;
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
  async function checkout(plan: string, explicitRenewalConsent = optIn) {
    if (usdCheckout.state !== "legacy" || busy || checkoutPending.current || renewalPending || quoteStale || !quoteVerified || paidCheckoutUnknown) return;
    if (plan === "team" && !activeTeam && planCode === "flex" && initial.subscription.flex_credits > 0) return;
    if (activeTeam && (plan === "team" || plan === "flex")) return;
    const offer = initial.plans[plan];
    if (!offer) return;
    const renew = plan === "team" && canOptIn && explicitRenewalConsent;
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
    if (busy || !renewalConfigured) return;
    const access = teamPaidUntil
      ? " Team access remains paid through " + teamPaidUntil + "."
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

  async function downgradeToFree() {
    if (busy || downgrade?.state !== "available" || !downgrade.paid_until) return;
    const paid = formatDashboardDate(downgrade.paid_until);
    const wait = downgrade.possible_go_wait_until
      ? " Free event capacity may not restore until " + formatDashboardDate(downgrade.possible_go_wait_until) +
        " after existing usage is reconciled."
      : " Free event capacity follows the existing allowance reconciliation.";
    if (!window.confirm("Downgrade to Free by turning off future Team renewals? Team access remains paid through " +
      paid + "." + wait + " No refund, immediate plan change, credit forfeiture, or project deletion is requested.")) return;
    setBusy(true);
    try {
      const response = await fetch(base + "/workspace-downgrade", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_plan:"free", expected_paid_until:downgrade.paid_until, confirm:true }),
      });
      const result = await response.json() as { detail?: string; workspace_downgrade?: unknown };
      const receipt = parseWorkspaceDowngrade(result.workspace_downgrade);
      if (!response.ok || receipt?.state !== "nonrenewing" || !receipt.paid_until ||
          Date.parse(receipt.paid_until) !== Date.parse(downgrade.paid_until))
        throw new Error(result.detail || "Downgrade scheduling could not be confirmed.");
      setConfirmedDowngrade({projectId, receipt});
      setOptIn(false);
      toast.success("Future Team renewals are off. Your paid access and existing usage are unchanged.");
      onRefresh();
    } catch (error) {
      toast.error((error as Error).message);
      onRefresh();
    } finally {
      setBusy(false);
    }
  }

  const fallbackWait = downgrade?.possible_go_wait_until && <p className="text-xs text-zinc-400">
    Free event capacity may not restore until <DashboardDate value={downgrade.possible_go_wait_until} /> after existing usage is reconciled.
  </p>;
  const freeAction = downgrade && downgrade.state !== "current_free" ? <div className="space-y-2 min-w-0">
    {downgrade.state === "available" ?
      <button type="button" disabled={busy} onClick={() => void downgradeToFree()}
        className="w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50">
        Downgrade to Free
      </button>
    : downgrade.state === "nonrenewing" ?
      <button type="button" disabled
        className="w-full py-2 rounded-lg text-xs font-medium bg-zinc-900 text-zinc-400 border border-zinc-800 cursor-not-allowed">
        Downgrade scheduled
      </button>
    : downgrade.state === "reconciliation_pending" ?
      <p role="status" className="text-xs text-zinc-300">Free allowance awaiting reconciliation</p>
    : <p className="text-xs text-zinc-400">{
      downgrade.state === "retain_flex" ? "Your Flex credits stay intact. Free is not scheduled." :
      downgrade.state === "flex_reconciliation_required" ? "Existing Flex history needs billing reconciliation before Free." :
      downgrade.state === "payment_pending" ? "Payment verification or billing review is pending. Free is not confirmed." :
      downgrade.state === "contract_managed" ? "Your Custom agreement is managed separately." :
      "Team access has no scheduled end date. Contact support for changes."
    }</p>}
  </div> : null;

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
        sandbox={usdCheckout.state === "sandbox" ? sandbox : undefined}
        checkoutBlocked={!quoteVerified || quoteStale || renewalPending || paidCheckoutUnknown}
        activeTeam={activeTeam}
        busy={busy}
        needsFlexFirst={planCode === "flex" && credits > 0}
        onCheckout={plan => void checkout(plan)}
        freeAction={freeAction}
        teamAction={canOptIn && !renewalEnabled && initial.plans.team ? (
          <label className="flex items-start gap-2 text-xs text-zinc-400">
            <input type="checkbox" checked={optIn} disabled={busy} onChange={event => setOptIn(event.target.checked)} />
            <span>Automatically renew every 30 days (optional). {formatMoney(initial.plans.team.currency, initial.plans.team.amount_major)} per renewal with an eligible card. Cancel anytime in Billing.</span>
          </label>
        ) : null}
        priceTools={usdCheckout.state === "legacy" && <div className="flex flex-wrap items-center gap-3 text-zinc-400">
          <CurrencySettlementNote />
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
      <CustomPlan key={projectId} project={projectId} plan={initial.commercial_plan} retention={initial.workspace_plan_features?.retention_days} />
      <section className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden min-w-0" aria-labelledby="history-heading">
        <div className="p-4 border-b border-zinc-800/90">
          <h2 id="history-heading" className="text-sm font-semibold text-zinc-100">Prepaid &amp; Subscription Payment History</h2>
        </div>
        {initial.records.length ? <div className="overflow-x-auto" role="region" aria-label="Payment history table" tabIndex={0}>
          <table className="w-full text-left border-collapse">
            <thead><tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-400 bg-[#0c0c0e]">
              <th scope="col" className="py-2.5 px-4">Date</th>
              <th scope="col" className="py-2.5 px-4">Description</th>
              <th scope="col" className="py-2.5 px-4">Reference</th>
              <th scope="col" className="py-2.5 px-4">Amount</th>
              <th scope="col" className="py-2.5 px-4 text-right">Status</th>
            </tr></thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {initial.records.map((item) => (
                <tr key={item.reference}>
                  <td className="py-3 px-4 font-mono text-zinc-400 whitespace-nowrap"><DashboardDate value={item.created_at}/></td>
                  <td className="py-3 px-4 text-zinc-200">{title(item.plan_code.replaceAll("_", " "))}</td>
                  <td className="py-3 px-4 font-mono text-[11px] text-zinc-400"><code>{item.reference}</code></td>
                  <td className="py-3 px-4 font-mono text-zinc-100 whitespace-nowrap"><HistoryAmount item={item}/></td>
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
        {showTeamControls && workspaceTeam && workspaceRenewalPanel && (
          <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-labelledby="workspace-team-renewal-heading">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <h2 id="workspace-team-renewal-heading" className="text-sm font-semibold text-zinc-100">Workspace Team renewal</h2>
                <p className="text-xs text-zinc-300" role="status">{workspaceRenewalStatus}</p>
                {teamPaidUntil && <p className="text-xs text-zinc-400">Team access is paid through <DashboardDate value={workspaceTeam.paid_until} />.</p>}
                {downgrade?.state === "nonrenewing" && <p className="text-xs text-zinc-400">Future Team renewals are off. Free fallback follows the paid period{fallbackWait ? "." : " and allowance reconciliation."}</p>}
                {fallbackWait}
                {workspaceTeam.active && <p className="text-xs text-zinc-400">Running out of credits does not end your paid period. Funded deliveries continue. Eligible new events may be held for up to 24 hours when credit holding is available; otherwise new intake may receive a retryable response.</p>}
                {downgrade?.state === "retain_flex" && <p className="text-xs text-zinc-400">Existing Flex credits stay intact.</p>}
                {workspaceTeam.payment_pending && (
                  <p className="text-xs text-zinc-400">A Team payment is still awaiting verification and may extend access.</p>
                )}
                {workspaceTeam.active && !teamPaidUntil && (
                  <p className="text-xs text-zinc-400">This workspace has Team access without a scheduled end date.</p>
                )}
              </div>
              {renewalConfigured ? (
                <button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 bg-zinc-900 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50" disabled={busy}
                  onClick={() => void stopWorkspaceTeamRenewal()}>Disable</button>
              ) : canEnableAtCheckout ? (
                <button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 bg-zinc-900 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50" disabled={busy}
                  aria-expanded={renewalEnableOpen} aria-controls="workspace-renewal-enable"
                  onClick={() => {setRenewalEnableOpen(open => !open);setRenewalConsent(false);}}>Enable</button>
              ) : null}
            </div>
            {!renewalConfigured && !canEnableAtCheckout && !workspaceTeam.payment_pending && (
              <p role="status" className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-xs text-zinc-300">
                {workspaceTeam.renewal_price_changed
                  ? "The Team price or GHS amount changed. No renewal charge was made. Select Team and confirm the new quote to continue."
                  : usdCheckout.state === "sandbox"
                  ? "Your current payment will not renew automatically. To buy another 30 days, select Team again and choose Renew Team. This starts a new checkout. Eligible checkouts offer optional automatic renewal before payment."
                  : usdCheckout.state === "checking" ? "Checking automatic renewal availability…"
                  : usdCheckout.state === "unavailable" ? "Checkout availability could not be verified. Reload billing to retry."
                  : activeTeam ? "You can opt in at an eligible Team checkout after your current paid period ends."
                  : "Automatic renewal requires an eligible Team checkout and a reusable card."}
              </p>
            )}
            {!renewalConfigured && canEnableAtCheckout && renewalEnableOpen && (
              <div id="workspace-renewal-enable" className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-2 text-xs text-zinc-300" role="region" aria-label="Enable Team automatic renewal">
                <p className="font-semibold text-zinc-100">Enable Team automatic renewal</p>
                {initial.plans.team && <p>Team {formatMoney(initial.plans.team.currency, initial.plans.team.amount_major)} per 30 days.</p>}
                <p>Automatic renewal requires explicit consent and a verified reusable card payment at an eligible Team checkout. Opening this panel does not initiate a payment or enable renewal.</p>
                <label className="flex items-start gap-2">
                  <input type="checkbox" checked={renewalConsent} onChange={e=>setRenewalConsent(e.target.checked)} disabled={busy} />
                  <span>I authorize the displayed Team price every 30 days on an eligible reusable card after the initial purchase, until cancelled.</span>
                </label>
                <button type="button" className="px-3 py-2 rounded-lg bg-indigo-600 text-white disabled:opacity-50" disabled={!renewalConsent || busy}
                  onClick={() => void checkout("team", true)}>Review Team checkout</button>
                <button type="button" className="px-3 py-2 rounded-lg border border-zinc-700" onClick={() => {setRenewalEnableOpen(false);setRenewalConsent(false);}}>Close</button>
              </div>
            )}
          </section>
        )}
        {showTeamControls && !workspaceRenewalPanel && (planCode === "team" || renewalEnabled || consentPending || renewalPending) && (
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
