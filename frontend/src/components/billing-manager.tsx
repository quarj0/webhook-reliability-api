"use client";

import toast from "react-hot-toast";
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
import { PlanFeatures } from "@/components/plan-features";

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
}: {
  projectId: string;
  initial: BillingResponse;
  reference?: string;
  projectLabel?: string;
}) {
  const [busy, setBusy] = useState(false);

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
  async function act(endpoint: string, data: Record<string, string>) {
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
    if (
      busy ||
      !window.confirm(
        "Continue to Paystack? The charge is " +
          formatMoney(
            initial.plans[plan].currency,
            initial.plans[plan].amount_major,
          ) +
          ". Your bank may apply its own exchange rate and fees.",
      )
    )
      return;
    setBusy(true);

    try {
      const reply = await act("/checkout", { plan_code: plan });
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
            . Monthly quotas reset at the start of each calendar month.
          </p>
        ) : (
          <p>
            This project has no recorded prepaid access period. The effective
            workspace allowance may include purchases on other projects.
          </p>
        )}
      </section>
      <section className="workspace-card" aria-labelledby="workspace-allowance-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="workspace-allowance-heading">Workspace allowance</h2>
            {allowance ? (
              <>
                <p>Effective plan: {title(allowance.effective_plan)}</p>
                {allowance.allowance_type === "monthly" && (
                  <p>{allowance.events_remaining != null ? `${allowance.events_remaining.toLocaleString()} monthly event units remaining` : allowance.event_quota === null ? "No monthly cap" : "Monthly balance unavailable"}{allowance.event_quota != null && ` of ${allowance.event_quota.toLocaleString()}`}.</p>
                )}
                {allowance.flex_credits_remaining != null && (
                  <p>{allowance.flex_credits_remaining.toLocaleString()} Flex credits remaining across the workspace.</p>
                )}
              </>
            ) : <p>Workspace allowance is unavailable. Check the project overview.</p>}
          </div>
        </div>
      </section>
      <section className="workspace-card" aria-labelledby="plan-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="plan-heading">Choose your plan</h2>
            <p>
              Checkout is charged in the plan’s settlement currency shown below.
              Payments are prepaid and processed by Paystack. By purchasing you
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
        <PlanFeatures />
        <div
          className="workspace-plan-grid billing-plan-options"
          aria-label="Available plans"
        >
          <article className="workspace-plan billing-plan-row">
            <div className="billing-plan-copy">
              <span className="kicker">STARTER</span>
              <h3>Free</h3>
              <p>
                1,000 workspace event units each calendar month, one active
                project, no team invitations and 7 days of terminal history.
              </p>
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
                <p>
                  {plan.billing_kind === "credits"
                    ? plan.credits_per_purchase.toLocaleString() +
                      " prepaid workspace event credits per bundle."
                    : plan.monthly_event_quota?.toLocaleString() +
                      " workspace event units per calendar month. Access lasts 30 days."}
                </p>
                {plan.description && (
                  <p className="workspace-muted">{plan.description}</p>
                )}
              </div>
              <div className="billing-plan-controls">
                <strong>
                  <DisplayPrice
                    amount={plan.amount_major}
                    settlementCurrency={plan.currency}
                  />
                </strong>
                {planCode === "flex" && code !== "flex" && credits > 0 ? (
                  <span className="workspace-muted">
                    Use remaining Flex credits first
                  </span>
                ) : (
                  <button
                    type="button"
                    className="workspace-button"
                    disabled={busy}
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
          New outbound events and manual replays consume one unit each; outbound
          fan-out counts each destination. Distinct accepted incoming events
          count once regardless of routing matches. Automatic retries and
          idempotent duplicates do not use extra units. Free/Team allowances
          reset each calendar month; eligible Flex credits carry forward and
          may cover usage after Team units are exhausted. Payment records are
          project-specific; allowances are workspace-wide, subject to the{" "}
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
