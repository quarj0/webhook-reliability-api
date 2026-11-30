"use client";

import toast from "react-hot-toast";
import {
  CurrencyControls,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "@/components/display-currency";
import { formatMoney } from "@/lib/display-currency";

import { useEffect, useRef, useState } from "react";
import { parseNotificationCredits } from "@/lib/notification-credits";
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { Usage } from "@/lib/types";
import type { BillingResponse } from "@/lib/console-entities";
import { WorkspaceAccountingNote } from "@/components/workspace-accounting-note";
import { PlanFeatures, UsageMeteringNote } from "@/components/plan-features";

const resourceLabels: Record<string, string> = {
  active_projects: "Active projects (workspace)",
  active_api_keys: "Active API keys (project)",
  active_destinations: "Active destinations (project)",
  active_sources: "Active sources (project)",
  active_routes: "Active routes (project)",
  reference_bindings: "Stored reference bindings (project)",
  registration_keys: "Active registration keys (project)",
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
  return <div className="mt-3"><p><strong>Configured resource allowances</strong></p><dl>{entries.map(({key,label,value}) => <div className="flex justify-between gap-3" key={key}><dt>{label}</dt><dd>{value.toLocaleString()}</dd></div>)}</dl><p className="workspace-muted text-sm">Unlisted limits are not confirmed by this server.</p></div>;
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
  const [busy, setBusy] = useState(false);
  const [quoteStale, setQuoteStale] = useState(false);
  const quoteVerified = initial.plan_quote_verification === true;
  const [optIn, setOptIn] = useState(false);
  const paidCheckoutPending = useRef(false);
  const [paidCheckoutUnknown, setPaidCheckoutUnknown] = useState(false);
  const notificationCredits = parseNotificationCredits(initial.notification_credits);

  const router = useRouter();
  const checkoutReturnKey = "hookstride:billing:checkout:" + projectId;
  useEffect(() => {
    const refreshAfterCheckout = () => {
      if (sessionStorage.getItem(checkoutReturnKey) === "1") {
        sessionStorage.removeItem(checkoutReturnKey);
        router.refresh();
      }
    };
    window.addEventListener("pageshow", refreshAfterCheckout);
    refreshAfterCheckout();
    return () => window.removeEventListener("pageshow", refreshAfterCheckout);
  }, [checkoutReturnKey, router]);
  const base = "/api/control/projects/" + projectId + "/billing";
  const planCode = initial.subscription.plan_code;
  const credits = initial.subscription.flex_credits;
  const subscription = initial.subscription;
  const renewalPending = subscription.renewal_pending === true;
  const renewalEnabled = subscription.auto_renew === true;
  const consentPending = subscription.renewal_consent_pending === true;
  const canOptIn = subscription.auto_renew_available === true && !renewalPending && !consentPending;
  const prepaid = allowance?.allowance_window === "prepaid_period";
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
    if (endpoint === "/checkout" && response.status === 409) {
      setQuoteStale(true);
      throw new Error("Plan quote changed. Reload billing and confirm the updated price.");
    }
    if (!response.ok)
      throw new Error(parsed.detail || "Billing operation failed.");
    return parsed;
  }
  async function checkout(plan: string) {
    if (busy || renewalPending || quoteStale || !quoteVerified) return;
    const renew = plan === "team" && canOptIn && optIn;
    const exact = formatMoney(initial.plans[plan].currency, initial.plans[plan].amount_major);
    if (!window.confirm(
      "Continue to Paystack? The charge is " + exact +
      (renew
        ? ". By opting in, you authorize " + exact + " every 30 days on an eligible reusable card until cancelled. You can cancel future renewals in Billing."
        : ". This purchase does not enroll a new automatic renewal.") +
      " Your bank may apply its own exchange rate and fees.",
    )) return;
    setBusy(true);

    try {
      const reply = await act("/checkout", { plan_code: plan, auto_renew: renew, expected_plan_amount_minor: Math.round(initial.plans[plan].amount_major * 100), expected_plan_currency: initial.plans[plan].currency });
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
        router.refresh(); return;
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
    } finally { paidCheckoutPending.current = false; setBusy(false); }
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
  async function verify(ref: string) {
    if (busy) return;
    setBusy(true);

    try {
      const reply = await act("/verify", { reference: ref });
      const messages: Record<string, string> = {
        abandoned: "Checkout abandoned. No plan or credits were added.",
        failed: "Payment failed. No plan or credits were added.",
        succeeded: "Payment confirmed. Your billing has been updated.",
        already: "Payment was already applied.",
        unpaid: "Paystack has not completed this transaction.",
        pending: "Verification is in progress. Please retry shortly.",
      };
      const message =
        messages[reply.status || ""] ||
        "Payment status: " + (reply.status || "unknown");
      if (["succeeded", "already"].includes(reply.status || ""))
        toast.success(message);
      else if (["failed", "abandoned"].includes(reply.status || ""))
        toast.error(message);
      else toast(message);
      router.refresh();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="workspace-panels">
      {notificationCredits && (notificationCredits.paid_admission_available || notificationCredits.balance > 0) && (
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
            <button
              className="workspace-button"
              disabled={busy}
              onClick={() => void verify(reference)}
            >
              {busy ? "Verifying…" : "Verify payment"}
            </button>
            <span className="workspace-muted">Reference: {reference}</span>
          </div>
        </section>
      )}
      <section
        className="workspace-card"
        aria-labelledby="current-plan-heading"
      >
        <div className="workspace-card-head">
          <div>
            <h2 id="current-plan-heading">Project purchase plan: {title(planCode)}</h2>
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
      {(planCode === "team" || renewalEnabled || consentPending || renewalPending) && (
        <section className="workspace-card" aria-labelledby="renewal-heading">
          <div className="workspace-card-head">
            <div>
              <h2 id="renewal-heading">Automatic renewal</h2>
              <p role="status">{renewalEnabled ? "On" : consentPending ? "Awaiting checkout verification" : "Off"}</p>
              {renewalPending && <p role="status">A renewal payment is awaiting verification. New checkout is temporarily unavailable.</p>}
              {renewalEnabled && subscription.current_period_end && (
                <p>Next renewal is due at the end of prepaid access: {new Date(subscription.current_period_end).toLocaleString("en-GB", { timeZone: "UTC" })} UTC.</p>
              )}
              {!renewalEnabled && !consentPending && !renewalPending && <p>Renew manually or opt in with an eligible card at your next Team checkout.</p>}
            </div>
            {(renewalEnabled || consentPending) && (
              <button type="button" className="workspace-button secondary" disabled={busy} onClick={() => void cancelRenewal()}>
                Turn off automatic renewal
              </button>
            )}
          </div>
        </section>
      )}
      <section className="workspace-card" aria-labelledby="workspace-allowance-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="workspace-allowance-heading">Workspace allowance</h2>
            {allowance ? (
              <>
                <p>Effective plan: {title(allowance.effective_plan)}</p>
                {allowance.allowance_type === "monthly" && (
                  <p>{allowance.events_remaining != null ? `${allowance.events_remaining.toLocaleString()} event units remaining` : allowance.event_quota === null ? "No event cap" : "Balance unavailable"}{allowance.event_quota != null && ` of ${allowance.event_quota.toLocaleString()}`}.</p>
                )}
                {prepaid && (
                  <div className="billing-periods">
                    <p>Team allowance is measured per paid 30-day period.</p>
                    {(allowance.team_periods ?? []).map((period, index) => (
                      <p key={period.start + ":" + index}>
                        {new Date(period.start).toLocaleString("en-GB", { timeZone: "UTC" })} – {new Date(period.end).toLocaleString("en-GB", { timeZone: "UTC" })} UTC: {period.used.toLocaleString()} used, {period.remaining == null ? "no cap" : period.remaining.toLocaleString() + " remaining"}.
                      </p>
                    ))}
                  </div>
                )}
                {allowance.flex_credits_remaining != null && (
                  <p>{allowance.flex_credits_remaining.toLocaleString()} Flex credits remaining across the workspace.</p>
                )}
              </>
            ) : <p>Workspace allowance is unavailable. Check the project overview.</p>}
            <WorkspaceAccountingNote allowance={allowance} />
          </div>
        </div>
      </section>
      <section className="workspace-card" aria-labelledby="plan-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="plan-heading">Choose your plan</h2>
            <p>
              Checkout is charged in the plan’s settlement currency shown below.
              Payments are prepaid and processed by Paystack. Team can renew automatically only with explicit opt-in and an eligible card. By purchasing you
              agree to the{" "}
              <Link href="/billing-policy" className="underline">
                Billing and Refund Policy
              </Link>{" "}
              and
              <Link href="/terms" className="underline">
                {" "}
                Terms of Service
              </Link>
              .
            </p>
          </div>
        </div>
        <CurrencyControls />
        {(!quoteVerified || quoteStale) && <p role="status" className="workspace-muted">Plan checkout is unavailable until the current price can be verified. <button type="button" className="workspace-button workspace-button-alt" onClick={() => window.location.reload()}>Reload billing</button></p>}
        <div
          className="workspace-plan-grid billing-plan-options"
          aria-label="Available plans"
        >
          <article className="workspace-plan billing-plan-row">
            <div className="billing-plan-copy">
              <span className="kicker">STARTER</span>
              <h3>Free</h3>
              <PlanFeatures code="free" />
              <ResourceLimits catalog={initial.resource_limits} plan="free" />
            </div>
            <div className="billing-plan-controls">
              <strong>
                <DisplayPrice amount={0} />
              </strong>
              {planCode === "free" ? (
                <span className="workspace-badge">Project plan</span>
              ) : (
                <span className="workspace-muted">Included when eligible</span>
              )}
            </div>
          </article>
          {Object.entries(initial.plans).map(([code, plan]) => (
            <article className="workspace-plan billing-plan-row" key={code}>
              <div className="billing-plan-copy">
                <span className="kicker">
                  {code === "team" ? "PREPAID" : "USAGE-BASED"}
                </span>
                <h3>{title(code)}</h3>
                {code === "team" || code === "flex" ? (
                  <PlanFeatures code={code} plan={plan} />
                ) : (
                  <p>{plan.description}</p>
                )}
                <ResourceLimits catalog={initial.resource_limits} plan={code} />
                {code === "team" && canOptIn && !renewalEnabled && (
                  <label className="billing-renewal-choice">
                    <input type="checkbox" checked={optIn} disabled={busy} onChange={(event) => setOptIn(event.target.checked)} />
                    <span>
                      <strong>Automatically renew every 30 days</strong>
                      <small>{formatMoney(plan.currency, plan.amount_major)} per renewal with a reusable card. Off by default; cancel anytime in Billing.</small>
                    </span>
                  </label>
                )}
                {code === "team" && !subscription.auto_renew_available && !renewalEnabled && (
                  <p className="workspace-muted">Automatic renewal is not available in this environment. Manual checkout remains available.</p>
                )}
              </div>
              <div className="billing-plan-controls">
                <strong>
                  <DisplayPrice
                    amount={plan.amount_major}
                    settlementCurrency={plan.currency}
                  />
                  {code === "team" ? <small> / 30 days</small> : code === "flex" ? <small> / bundle</small> : null}
                </strong>
                {planCode === "flex" && code !== "flex" && credits > 0 ? (
                  <span className="workspace-muted">
                    Use remaining Flex credits first
                  </span>
                ) : (
                  <button
                    type="button"
                    className="workspace-button"
                    disabled={busy || renewalPending || quoteStale || !quoteVerified}
                    onClick={() => void checkout(code)}
                  >
                    {busy
                      ? "Working…"
                      : plan.billing_kind === "credits"
                        ? "Buy credits →"
                        : "Choose Team →"}
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
        <p className="workspace-note workspace-metering-note">
          <UsageMeteringNote />{" "}
          Payment records are project-specific; allowances are workspace-wide.
          See the{" "}
          <Link href="/billing-policy">Billing and Refund Policy</Link> and{" "}
          <Link href="/terms">Terms</Link>.
        </p>
      </section>
      {(initial.refunds ?? []).length > 0 && (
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
      <section className="workspace-card" aria-labelledby="history-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="history-heading">Payment history</h2>
            <p>
              Payment attempts for{" "}
              <strong>{projectLabel || "this project"}</strong>.
            </p>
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
                {initial.records.map((item) => (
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
                      {money(item.currency, item.amount_minor)}
                    </td>
                    <td data-label="Status">
                      <span
                        className={
                          "billing-status billing-status-" + item.status
                        }
                      >
                        {title(item.status)}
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
