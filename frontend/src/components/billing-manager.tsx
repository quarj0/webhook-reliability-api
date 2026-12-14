"use client";

import toast from "react-hot-toast";
import { BillingManager as LegacyBillingManager } from "@/components/legacy-billing-manager";
import { Info } from "lucide-react";
import { UsdSandboxCheckout, useUsdCheckout } from "@/components/usd-sandbox-checkout";
import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
  useDisplayCurrency,
} from "@/components/display-currency";
import { displayPrice, formatMoney, paymentHistoryDisplay } from "@/lib/display-currency";

import { useEffect, useId, useRef, useState, useTransition } from "react";
import { parseNotificationCredits } from "@/lib/notification-credits";
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { Usage } from "@/lib/types";
import type { BillingResponse } from "@/lib/console-entities";
import { formatAllowanceCountdown, nextUtcMonth } from "@/lib/workspace-allowance";
import { isUnresolvedPayment, paymentStatusLabel, paymentReturnMessage, isFinalVerification, verifyReturnedPayment } from "@/lib/payment-status";

const resourceLabels: Record<string, string> = {
  active_projects: "Active projects",
  active_api_keys: "Active API keys",
  active_destinations: "Active destinations",
  active_sources: "Active sources",
  active_routes: "Active routes",
  reference_bindings: "Stored reference bindings",
  registration_keys: "Active registration keys",
};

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
function ResourceLimits({catalog, plan}: {catalog: unknown; plan: string}) {
  if (!catalog || typeof catalog !== "object" || !Object.hasOwn(catalog, plan)) return null;
  const limits = (catalog as Record<string, unknown>)[plan];
  if (!limits || typeof limits !== "object") return null;
  const entries = Object.entries(resourceLabels).flatMap(([key, label]) => {
    const value = (limits as Record<string, unknown>)[key];
    return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? [{key, label, value}] : [];
  });
  if (!entries.length) return null;
  return <div className="hs-plan-limits"><h4>Resource limits</h4><dl>{entries.map(({key,label,value}) => <div key={key}><dt>{label}{key!=="active_projects"&&<LimitInfo label={label}/>}</dt><dd>{value.toLocaleString()}</dd></div>)}</dl></div>;
}
function LimitInfo({label}:{label:string}) {
  const [open,setOpen]=useState(false);
  const tooltipId=useId();
  return <span className="hs-plan-info" onMouseLeave={()=>setOpen(false)}><button type="button" aria-label={label+" scope: per project"} aria-describedby={open?tooltipId:undefined} aria-expanded={open} onMouseEnter={()=>setOpen(true)} onFocus={()=>setOpen(true)} onBlur={()=>setOpen(false)} onClick={()=>setOpen(true)} onKeyDown={event=>{if(event.key==="Escape")setOpen(false);}}><Info size={13} aria-hidden="true"/></button>{open&&<span id={tooltipId} className="hs-plan-tooltip" role="tooltip">Per project</span>}</span>;

}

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
};

export function BillingManager(props: BillingManagerProps) {
  // Older production control planes do not report quote verification.
  // An explicitly disabled capability must never fall back to unverified checkout.
  if (props.initial.plan_quote_verification === undefined) return <LegacyBillingManager {...props} />;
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
}: BillingManagerProps) {
  const { currency, rates } = useDisplayCurrency();
  const paymentHistory = initial.records.map((record) => ({
    record,
    display: paymentHistoryDisplay(record.amount_minor, record.currency, currency, rates),
  }));
  const hasConvertedPayments = paymentHistory.some(({ display }) => display.estimated);
  const [billingTab, setBillingTab] = useState<"overview"|"plans"|"history">(reference ? "history" : "overview");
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
  const planFeatures = initial.workspace_plan_features;

  const router = useRouter();
  const checkoutReturnKey = "hookstride:billing:checkout:" + projectId;
  useEffect(() => {
    const refreshAfterCheckout = () => {
      if (sessionStorage.getItem(checkoutReturnKey) === "1") {
        sessionStorage.removeItem(checkoutReturnKey);
        checkoutPending.current = false;
        setBusy(false);
        router.refresh();
      }
    };
    window.addEventListener("pageshow", refreshAfterCheckout);
    refreshAfterCheckout();
    return () => window.removeEventListener("pageshow", refreshAfterCheckout);
  }, [checkoutReturnKey, router]);
  const base = "/api/control/projects/" + projectId + "/billing";
  const usdCheckout = useUsdCheckout(base);
  const planCode = initial.subscription.plan_code;
  const credits = initial.subscription.flex_credits;
  const subscription = initial.subscription;
  const workspaceTeam = initial.workspace_team_change;
  const activeTeam = workspaceTeam?.active ?? (allowance?.effective_plan === "team");
  const teamPaidUntil = workspaceTeam?.paid_until
    ? new Date(workspaceTeam.paid_until).toLocaleDateString("en-GB", { dateStyle: "medium", timeZone: "UTC" })
    : null;
  const nextWorkspacePlan = workspaceTeam?.next_plan === "flex" ? "Flex" : "Free";
  const workspaceRenewalPanel = workspaceTeam?.active || workspaceTeam?.renewal_configured;
  // Flex event credits currently use a Flex plan checkout, not a Team add-on.
  const offers = Object.entries(initial.plans).filter(([code]) =>
    code !== "free" && !(activeTeam && code === "flex"),
  );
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
    router.refresh();
    setClock(previous => previous && ({ ...previous, monthEnd: nextUtcMonth(previous.now) }));
  }, [calendarAllowance, clock, router]);

  async function act(endpoint: string, data: Record<string, string | boolean | number>) {
    const response = await fetch(base + endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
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
    if (usdCheckout.state !== "legacy" || busy || checkoutPending.current || renewalPending || quoteStale || !quoteVerified) return;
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
      const url = new URL(reply.authorization_url);
      if (
        url.protocol !== "https:" ||
        !(
          url.hostname === "paystack.com" ||
          url.hostname.endsWith(".paystack.com")
        )
      ) {
        throw new Error("Unexpected payment destination.");
      }
      sessionStorage.setItem(checkoutReturnKey, "1");
      window.location.assign(url.toString());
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
        router.refresh();
        paidCheckoutPending.current = false;
        setBusy(false);
        return;
      }
      const result = await response.json();
      if (!response.ok || typeof result.authorization_url !== "string") throw new Error("unconfirmed");
      const url = new URL(result.authorization_url);
      if (url.protocol !== "https:" || url.username || url.password ||
          !(url.hostname === "paystack.com" || url.hostname.endsWith(".paystack.com"))) throw new Error("unconfirmed");
      sessionStorage.setItem(checkoutReturnKey, "1");
      window.location.assign(url.toString());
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
      router.refresh();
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
      router.refresh();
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
  useEffect(() => {
    if (!reference || recordFinal) return;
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
      router.refresh();
    });
    return () => controller.abort();
  }, [base, reference, recordFinal, router]);

  const unresolved = initial.records.some((record) => isUnresolvedPayment(record.status));
  useEffect(() => {
    if (!unresolved || refreshPending) return;
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible") startRefresh(() => router.refresh());
    }, 15000 + Math.floor(Math.random() * 5000));
    return () => window.clearInterval(interval);
  }, [unresolved, refreshPending, router, startRefresh]);

  const returnedStatus = recordFinal ? returnedRecord?.status :
    (returnResult && returnResult.reference === reference ? returnResult.status : returnedRecord?.status);
  const returnMessage = paymentReturnMessage(returnedStatus);
  return (
    <div className="workspace-panels">
      <nav aria-label="Billing sections" className="workspace-actions">{([["overview","Overview"],["plans","Plans & credits"],["history","Payment history"]] as const).map(([id,label])=><button type="button" key={id} aria-pressed={billingTab===id} className={"workspace-button"+(billingTab===id?"":" workspace-button-alt")} onClick={()=>setBillingTab(id)}>{label}</button>)}</nav>
      {billingTab === "plans" && notificationCredits && (notificationCredits.paid_admission_available || notificationCredits.balance > 0) && (
        <section className="workspace-card" aria-labelledby="notification-credit-heading">
          <div className="workspace-card-head"><div><h2 id="notification-credit-heading">Notification credits</h2>
            <p>Separate workspace balance for opted-in extra notifications. Event credits and plan renewals are unaffected.</p></div></div>
          <p><strong>{notificationCredits.balance.toLocaleString()}</strong> credits available</p>
          {notificationCredits.offer && <div className="workspace-actions">
            <button className="workspace-button" disabled={busy || paidCheckoutUnknown} onClick={() => void buyNotificationCredits()}>
              Buy {notificationCredits.offer.quantity.toLocaleString()} credits · {formatMoney(notificationCredits.offer.currency, notificationCredits.offer.amount_minor / 100)}
            </button>
          </div>}
          {paidCheckoutUnknown && <p role="alert">Checkout unconfirmed. Review payment history and refresh before attempting another purchase.</p>}
          <Link href={"/dashboard/projects/" + projectId + "/alerts"} className="workspace-back">Manage paid alert preferences</Link>
        </section>
      )}
      {reference && (
        <section className="workspace-card" aria-labelledby="return-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="return-heading">Returned from Paystack</h2>
            </div>
          </div>
          <div className="workspace-actions">
            <p role="status">{returnMessage}</p>
            <span className="workspace-muted">Reference: {reference}</span>
          </div>
        </section>
      )}
      <section
        hidden={billingTab !== "overview"}
        className="workspace-card"
        aria-labelledby="current-plan-heading"
      >
        <div className="workspace-card-head">
          <div>
            <h2 id="current-plan-heading">Current plan: {title(allowance?.effective_plan ?? planCode)}</h2>
          </div>
          <span className="workspace-badge">{title(subscription.status)}</span>
        </div>
        {planCode === "flex" ? (
          <p className="workspace-note">
            <strong>{credits.toLocaleString()} event credits recorded for this project.</strong>{" "}
            Eligible credits can be used across workspace projects. Automatic
            retries do not consume additional credits.
          </p>
        ) : subscription.current_period_end ? (
          <p>
            Prepaid access ends{" "}
            {new Date(subscription.current_period_end).toLocaleDateString(
              "en-GB",
              { day: "numeric", month: "short", year: "numeric" },
            )}
            . {planCode === "team" && (prepaid ? "Team allowance resets only when the next paid 30-day period begins." : "Check the workspace allowance for the active metering window.")}
          </p>
        ) : (
          <p>
            This project has no recorded prepaid access period. The effective
            workspace allowance may include purchases on other projects.
          </p>
        )}
      </section>
      {(billingTab === "overview" || billingTab === "plans") && workspaceTeam && workspaceRenewalPanel && (
        <section className="workspace-card" aria-labelledby="workspace-team-renewal-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="workspace-team-renewal-heading">Workspace Team renewal</h2>
              <p role="status">{workspaceTeam.renewal_configured ? "On or awaiting verification" : "Off"}</p>
              {teamPaidUntil && <p>Team access is paid through {teamPaidUntil} UTC.</p>}
              {teamPaidUntil && !workspaceTeam.renewal_configured && !workspaceTeam.payment_pending && (
                <p>All projects in this workspace switch to {nextWorkspacePlan} after this period.</p>
              )}
              {workspaceTeam.payment_pending && (
                <p>A Team payment is still awaiting verification and may extend access.</p>
              )}
              {workspaceTeam.active && !teamPaidUntil && (
                <p>This workspace has Team access without a scheduled end date.</p>
              )}
            </div>
            {workspaceTeam.renewal_configured && (
              <button type="button" className="workspace-button secondary" disabled={busy}
                onClick={() => void stopWorkspaceTeamRenewal()}>
                {teamPaidUntil && !workspaceTeam.payment_pending
                  ? "Switch to " + nextWorkspacePlan + " at period end" : "Turn off workspace Team renewals"}
              </button>
            )}
          </div>
        </section>
      )}
      {(billingTab === "overview" || billingTab === "plans") && !workspaceRenewalPanel && (planCode === "team" || renewalEnabled || consentPending || renewalPending) && (
        <section className="workspace-card" aria-labelledby="renewal-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="renewal-heading">Automatic renewal</h2>
              <p role="status">{renewalEnabled ? "On" : consentPending ? "Awaiting checkout verification" : "Off"}</p>
              {renewalPending && <p role="status">A renewal payment is awaiting verification. New checkout is temporarily unavailable.</p>}
              {renewalEnabled && subscription.current_period_end && (
                <p>Next renewal is due at the end of prepaid access: {new Date(subscription.current_period_end).toLocaleString("en-GB", { timeZone: "UTC" })} UTC.</p>
              )}
              {!renewalEnabled && !consentPending && !renewalPending && (
                <p>{subscription.auto_renew_available
                  ? "Renew manually or opt in with an eligible card at your next Team checkout."
                  : "You can renew Team manually."}</p>
              )}
            </div>
            {(renewalEnabled || consentPending) && (
              <button type="button" className="workspace-button secondary" disabled={busy} onClick={() => void cancelRenewal()}>
                Turn off automatic renewal
              </button>
            )}
          </div>
        </section>
      )}
      <section hidden={billingTab !== "overview"} className="workspace-card" aria-labelledby="workspace-allowance-heading">
        <div className="workspace-card-head">
          <h2 id="workspace-allowance-heading">Workspace allowance</h2>
          {allowance && <span className="workspace-badge">{title(allowance.effective_plan)}</span>}
        </div>
        {allowance ? (
          <>
            {allowance.allowance_type === "monthly" && (
              <>
                <p>
                  <strong>{allowance.events_remaining != null
                    ? allowance.events_remaining.toLocaleString()
                    : allowance.event_quota === null ? "Unlimited" : "Balance unavailable"}</strong>
                  {allowance.events_remaining != null && (
                    <> {allowance.event_quota != null && <>of {allowance.event_quota.toLocaleString()} </>}events remaining</>
                  )}
                </p>
                {allowance.event_quota != null && allowance.event_quota > 0 && allowance.events_remaining != null && (
                  <meter
                    className="billing-allowance-meter"
                    aria-label="Events remaining"
                    min={0}
                    max={allowance.event_quota}
                    value={Math.min(allowance.events_remaining, allowance.event_quota)}
                  />
                )}
                {calendarAllowance && clock && (
                  <p className="workspace-muted" title={new Date(clock.monthEnd).toLocaleString()}>
                    Resets {formatAllowanceCountdown(clock.monthEnd, clock.now)}
                  </p>
                )}
                {prepaid && (
                  <div className="billing-periods">
                    {(allowance.team_periods ?? []).map((period, index) => (
                      <p className="workspace-muted" key={period.start + ":" + index}>
                        {period.remaining == null ? "Unlimited" : period.remaining.toLocaleString() + " remaining"} ·{" "}
                        {clock ? (
                          <span title={new Date(period.end).toLocaleString()}>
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
              <p><strong>{allowance.flex_credits_remaining.toLocaleString()}</strong> Flex credits remaining</p>
            )}
            {(allowance.workspace_go_events_reserved ?? 0) > 0 && (
              <p className="workspace-muted">{allowance.workspace_go_events_reserved!.toLocaleString()} events reserved (already excluded from the remaining balance).</p>
            )}
          </>
        ) : <p>Workspace allowance is unavailable. Check the project overview.</p>}
      </section>
      {billingTab === "plans" && planFeatures && (
        <section className="workspace-card" aria-labelledby="plan-access-heading">
          <h2 id="plan-access-heading">Features on your {title(planFeatures.plan)} plan</h2>
          <dl>
            {Object.entries(featureLabels).map(([key, label]) => {
              const included = planFeatures.included[key];
              if (typeof included !== "boolean") return null;
              let status = included ? "Included" : "Upgrade required";
              if (included && planFeatures.available?.[key] === false) status += " · unavailable here";
              return (
                <div className="flex justify-between gap-3" key={key}>
                  <dt>{label}</dt>
                  <dd>{status}</dd>
                </div>
              );
            })}
          </dl>
          <ResourceLimits catalog={initial.resource_limits} plan={planFeatures.plan} />
        </section>
      )}
      {billingTab === "overview" && <div className="workspace-actions"><button type="button" className="workspace-button" onClick={()=>setBillingTab("plans")}>{activeTeam?"Manage plan":"Upgrade or buy credits"}</button></div>}
      {billingTab==="plans"&&<section className="workspace-card" aria-labelledby="compare-plan-heading">
        <div className="workspace-card-head"><div><h2 id="compare-plan-heading">Compare plans</h2><p>Team is prepaid for 30 days and ends automatically unless automatic renewal is enabled. Flex credits are purchased once.</p><p className="workspace-muted">Compare included features, event allowances and resource limits.</p></div></div>
        <div className="workspace-plan-grid hs-plan-comparison" aria-label="Compare plan allowances">
          {(["free","flex","team"] as const).map(code=>{
            const offer=initial.plans[code];
            // Legacy billing responses omit Free from the purchasable catalog.
            // Show its card, but only display an allowance the server confirms.
            const effectivePlan=allowance?.effective_plan??planCode;
            const quantity=code==="flex"?offer?.credits_per_purchase:
              offer?.monthly_event_quota??(code==="free"?(initial.free_monthly_event_quota??(effectivePlan==="free"&&allowance?.allowance_type==="monthly"?allowance.event_quota:null)):null);
            const confirmed=typeof quantity==="number"&&Number.isSafeInteger(quantity)&&quantity>=0;
            return <article key={code} className="workspace-plan">
              <div className="workspace-card-head"><h3>{title(code)}</h3>{effectivePlan===code&&<span className="workspace-badge">Current plan</span>}</div>
              <p>{offer?.description??(code==="free"?"Start without a paid subscription.":"Plan details are not reported by this server.")}</p>
              <p><strong>{confirmed?quantity.toLocaleString()+(code==="flex"?" event credits":" events"):"Allowance not reported"}</strong></p>
              <p className="workspace-muted">{code==="free"?"Calendar-month reset · no payment":code==="flex"?"One-time prepaid credits":"30-day prepaid period · optional automatic renewal"}</p>
              {!initial.plan_feature_catalog?.[code]&&<p className="workspace-muted">Feature comparison is unavailable. Refresh Billing to check the current catalog.</p>}
              {initial.plan_feature_catalog?.[code]&&<ul className="plan-feature-list" aria-label={title(code)+" plan features"}>
                {Object.entries(featureLabels).map(([feature,label])=>{
                  const included=initial.plan_feature_catalog?.[code]?.[feature];
                  return typeof included==="boolean"?<li key={feature}><span aria-hidden="true" className="plan-feature-mark">{included?"✓":"—"}</span><span>{label} <small className="workspace-muted">· {included?"Included":"Not included"}</small></span></li>:null;
                })}
              </ul>}
              <ResourceLimits catalog={initial.resource_limits} plan={code}/>
            </article>;
          })}
        </div>
      </section>}
      <section hidden={billingTab !== "plans"} className="workspace-card" aria-labelledby="plan-heading">
        <div className="workspace-card-head">
          <h2 id="plan-heading">{activeTeam ? "Your plan" : "Upgrade"}</h2>
        </div>
        <div className="billing-display-settings">
          <CurrencyControls />
          <CurrencySettlementNote className="billing-currency-note" />
        </div>
        {usdCheckout.state === "checking" && <p role="status">Checking checkout availability…</p>}
        {usdCheckout.state === "unavailable" && <p role="status">Checkout availability could not be verified. Reload billing to retry.</p>}
        {usdCheckout.state === "sandbox" ? (
          <UsdSandboxCheckout
            key={projectId}
            base={base}
            offers={usdCheckout.offers}
            activeTeam={activeTeam}
            flexCreditsRemain={planCode === "flex" && credits > 0}
            blocked={busy || renewalPending || paidCheckoutUnknown}
            checkoutReturnKey={checkoutReturnKey}
          />
        ) : <>
        {(!quoteVerified || quoteStale) && <p role="status" className="workspace-muted">Plan checkout is unavailable until the current price can be verified. <button type="button" className="workspace-button workspace-button-alt" onClick={() => window.location.reload()}>Reload billing</button></p>}
        <div
          className="workspace-plan-grid billing-plan-options"
          aria-label="Upgrade and renewal options"
        >
          {offers.map(([code, plan]) => (
            <article className="workspace-plan billing-plan-row" key={code}>
              <div className="billing-plan-copy">
                <h3>{title(code)}</h3>
                {code === "flex" && flexMax > 1 && (
                  <div className="billing-flex-quantity">
                    <label className="workspace-field">
                      <span>Credits to buy</span>
                      <select
                        value={flexBundles}
                        disabled={busy || quoteStale || renewalPending}
                        onChange={(event) => setSelectedBundles(Number(event.target.value))}
                      >
                        {Array.from({ length: flexMax }, (_, index) => index + 1).map((count) => {
                          const exactTotal = Math.round(plan.amount_major * 100) * count / 100;
                          const display = displayPrice(exactTotal, plan.currency, currency, rates);
                          const price = (display.estimated ? "≈ " : "") + formatMoney(display.currency, display.amount);
                          const credits = (count * plan.credits_per_purchase).toLocaleString("en-GB");
                          return <option key={count} value={count}>{`${price} · ${credits} credits`}</option>;
                        })}
                      </select>
                    </label>
                    <small className="workspace-muted">One payment. Unused credits carry forward.</small>
                  </div>
                )}
                {code === "flex" && flexMax === 1 && (
                  <p className="workspace-muted">
                    One bundle per payment is available here. Unused credits carry forward.
                  </p>
                )}
                {code === "team" && !activeTeam && canOptIn && !renewalEnabled && (
                  <label className="billing-renewal-choice">
                    <input type="checkbox" checked={optIn} disabled={busy} onChange={(event) => setOptIn(event.target.checked)} />
                    <span>
                      <span className="billing-renewal-title">Automatically renew every 30 days</span>
                      <small>Optional. {formatMoney(plan.currency, plan.amount_major)} per renewal with an eligible card. Cancel anytime in Billing.</small>
                    </span>
                  </label>
                )}
                {code === "team" && !activeTeam && !subscription.auto_renew_available && !renewalEnabled && (
                  <p className="billing-renewal-unavailable">Automatic renewal is unavailable here. You can still renew manually.</p>
                )}
              </div>
              <div className="billing-plan-controls">
                <span className="billing-offer-price">
                  <DisplayPrice
                    amount={code === "flex" ? Math.round(plan.amount_major * 100) * flexBundles / 100 : plan.amount_major}
                    settlementCurrency={plan.currency}
                    compact
                  />
                  {code === "team" && <span> / 30 days</span>}
                  {code === "flex" && (
                    <span aria-live="polite"> / {(plan.credits_per_purchase * flexBundles).toLocaleString("en-GB")} event credits</span>
                  )}
                </span>
                {planCode === "flex" && code !== "flex" && credits > 0 ? (
                  <span className="workspace-muted">
                    Use remaining Flex credits first
                  </span>
                ) : (
                  <button
                    type="button"
                    className="workspace-button"
                    disabled={usdCheckout.state !== "legacy" || busy || renewalPending || quoteStale || !quoteVerified || (code === "team" && activeTeam)}
                    onClick={() => void checkout(code)}
                  >
                    {code === "team" && activeTeam
                      ? "Current plan"
                      : busy
                      ? "Working…"
                      : plan.billing_kind === "credits"
                        ? "Buy credits →"
                        : planCode === code
                          ? "Renew Team →"
                          : "Upgrade to " + title(code) + " →"}
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
        </>}
        <p className="workspace-muted">
          By continuing, you agree to the{" "}
          <Link href="/billing-policy" className="underline">Billing and Refund Policy</Link>
          {" "}and{" "}
          <Link href="/terms" className="underline">Terms of Service</Link>.
        </p>
      </section>
      {billingTab === "history" && (initial.refunds ?? []).length > 0 && (
        <section className="workspace-card" aria-labelledby="refund-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="refund-heading">Refund history</h2>
              <p>Provider-confirmed refunds for this project.</p>
            </div>
          </div>
          <div className="workspace-scroll billing-history-scroll">
            <table className="workspace-table billing-history-table billing-refund-table">
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col">Payment</th>
                  <th scope="col">Amount</th>
                  <th scope="col">Status</th>
                  <th scope="col">Billing access</th>
                </tr>
              </thead>
              <tbody>
                {(initial.refunds ?? []).map((refund) => (
                  <tr key={refund.id}>
                    <td data-label="Date">
                      {new Date(refund.updated_at).toLocaleDateString("en-GB", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                      })}
                    </td>
                    <td data-label="Payment">
                      <code>{refund.payment_reference}</code>
                    </td>
                    <td data-label="Amount">
                      {money(refund.currency, refund.amount_minor)}
                    </td>
                    <td data-label="Status">
                      <span
                        className={
                          "billing-status billing-status-" + refund.status
                        }
                      >
                        {title(refund.status.replace("-", " "))}
                      </span>
                    </td>
                    <td data-label="Billing access">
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
      <section hidden={billingTab !== "history"} className="workspace-card" aria-labelledby="history-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="history-heading">Payment history</h2>
            <p>
              Payment attempts for{" "}
              <strong>{projectLabel || "this project"}</strong>.
            </p>
            {hasConvertedPayments && (
              <p>Converted amounts use current rates. Select GHS to see the original amounts.</p>
            )}
          </div>
        </div>
        {initial.records.length ? (
          <div className="workspace-scroll billing-history-scroll">
            <table className="workspace-table billing-history-table">
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col">Reference</th>
                  <th scope="col">Plan</th>
                  <th scope="col">Amount</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {paymentHistory.map(({ record: item, display }) => (
                  <tr key={item.reference}>
                    <td data-label="Date">
                      {new Date(item.created_at).toLocaleDateString("en-GB", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                      })}
                    </td>
                    <td data-label="Reference">
                      <code>{item.reference}</code>
                    </td>
                    <td data-label="Plan">{title(item.plan_code)}</td>
                    <td data-label="Amount">
                      {display.label}
                    </td>
                    <td data-label="Status">
                      <span
                        className={
                          "billing-status billing-status-" + item.status
                        }
                      >
                        {paymentStatusLabel(item.status)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="workspace-empty">
            No payments recorded for this project.
          </div>
        )}
      </section>
    </div>
  );
}
