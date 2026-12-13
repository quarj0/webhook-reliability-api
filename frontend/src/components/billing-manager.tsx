"use client";

import toast from "react-hot-toast";
import { UsdCheckout, useUsdCheckout } from "@/components/usd-checkout";
import {
  CurrencyControls,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "@/components/display-currency";
import { formatMoney } from "@/lib/display-currency";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { Usage } from "@/lib/types";
import type { BillingResponse } from "@/lib/console-entities";
import { formatAllowanceCountdown, nextUtcMonth } from "@/lib/billing-countdown";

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
  const [optIn, setOptIn] = useState(false);

  const router = useRouter();
  const checkoutReturnKey = "hookstride:billing:checkout:" + projectId;
  useEffect(() => {
    const refreshAfterCheckout = (event?: PageTransitionEvent) => {
      if (sessionStorage.getItem(checkoutReturnKey) === "1") {
        sessionStorage.removeItem(checkoutReturnKey);
        if (event?.persisted) {
          // A cached document retains checkout locks and stale plan data.
          // Start a fresh authenticated Billing load before another purchase.
          window.location.reload();
          return;
        }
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

  async function act(endpoint: string, data: Record<string, string | boolean>) {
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
    if (!response.ok)
      throw new Error(parsed.detail || "Billing operation failed.");
    return parsed;
  }
  async function checkout(plan: string) {
    if (busy || renewalPending || usdCheckout.state !== "legacy") return;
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
      const reply = await act("/checkout", renew ? { plan_code: plan, auto_renew: true } : { plan_code: plan });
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
                    <> {allowance.event_quota != null && <>of {allowance.event_quota.toLocaleString()} </>}event units remaining</>
                  )}
                </p>
                {allowance.event_quota != null && allowance.event_quota > 0 && allowance.events_remaining != null && (
                  <meter
                    className="billing-allowance-meter"
                    aria-label="Remaining event allowance"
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
              <p className="workspace-muted">{allowance.workspace_go_events_reserved!.toLocaleString()} units reserved (already excluded from the remaining balance).</p>
            )}
          </>
        ) : <p>Workspace allowance is unavailable. Check the project overview.</p>}
      </section>
      <section className="workspace-card" aria-labelledby="plan-heading">
        <div className="workspace-card-head">
          <h2 id="plan-heading">Upgrade</h2>
        </div>
        {usdCheckout.state === "checking" && <p role="status">Checking checkout availability…</p>}
        {usdCheckout.state === "unavailable" && <p role="status">Checkout availability could not be verified. Reload Billing before attempting a payment.</p>}
        {usdCheckout.state === "usd" && <UsdCheckout
          key={projectId} base={base} offers={usdCheckout.offers} testMode={usdCheckout.testMode}
          activeTeam={planCode === "team" && subscription.status === "active" && Boolean(subscription.current_period_end && Date.parse(subscription.current_period_end) > Date.now())}
          flexCreditsRemain={planCode === "flex" && credits > 0}
          blocked={busy || renewalPending || consentPending} checkoutReturnKey={checkoutReturnKey}/>}
        {usdCheckout.state === "legacy" && <>
        <CurrencyControls />
        <div
          className="workspace-plan-grid billing-plan-options"
          aria-label="Upgrade and renewal options"
        >
          {Object.entries(initial.plans).filter(([code]) => code !== "free").map(([code, plan]) => (
            <article className="workspace-plan billing-plan-row" key={code}>
              <div className="billing-plan-copy">
                <h3>{title(code)}</h3>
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
                    disabled={busy || renewalPending}
                    onClick={() => void checkout(code)}
                  >
                    {busy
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
