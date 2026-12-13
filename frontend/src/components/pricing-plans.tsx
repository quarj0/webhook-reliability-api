"use client";

import { useEffect, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parsePublicUsdOffers, type PublicUsdOffers } from "@/lib/public-usd-offers";

import {
  CurrencyControls,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { PlanFeatures, UsageMeteringNote } from "./plan-features";

type Offers = { mode: "checking" | "legacy" | "unavailable" } |
  { mode: "usd"; catalog: PublicUsdOffers };

function UsdAmount({ minor }: { minor: number }) {
  const label = new Intl.NumberFormat("en-US", { currency: "USD", style: "currency" }).format(minor / 100);
  return <span className="display-price">{label}</span>;
}

export function PricingPlans() {
  const [offers, setOffers] = useState<Offers>({ mode: "checking" });
  useEffect(() => {
    let revision = 0;
    let active = true;
    async function refresh() {
      const current = ++revision;
      setOffers({ mode: "checking" });
      const result = await boundedBackendRead(
        signal => fetch("/api/public-usd-offers", { signal, cache: "no-store", credentials: "omit" }),
        async response => parsePublicUsdOffers(await response.json()), 4000,
      );
      if (!active || current !== revision) return;
      if (result?.status === 404) setOffers({ mode: "legacy" });
      else if (result?.status === 200 && result.data) setOffers({ mode: "usd", catalog: result.data });
      else setOffers({ mode: "unavailable" });
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) void refresh();
    }
    void refresh();
    window.addEventListener("pageshow", onPageShow);
    return () => {
      active = false;
      window.removeEventListener("pageshow", onPageShow);
    };
  }, []);

  const catalog = offers.mode === "usd" ? offers.catalog : null;
  const legacy = offers.mode === "legacy";
  const units = (count: number) => count.toLocaleString("en-US");
  return (
    <DisplayCurrencyProvider>
      <section className="section" id="pricing">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">PRICING</span>
            <h2>Simple, flexible pricing.</h2>
            <p>
              Build, test and launch with Free, purchase credits as you need them with Flex,
              or choose Team for a prepaid period.
              No postpaid overage charges.
            </p>
          </div>
          {legacy && <CurrencyControls compact />}
          <p className="pricing-currency-note">All payments are charged in GHS.</p>
          <p className="pricing-catalog-note" role="status">
            {catalog
              ? "Review the exact GHS total before confirming checkout. Existing purchases keep their terms."
              : legacy
                ? "Your workspace’s checkout confirms your price and allowance. Existing purchases keep their terms."
                : offers.mode === "checking" ? "Checking current offers." : "See your workspace’s Billing page for current prices."}
          </p>
          <section id="plan-comparison" className="feature-grid pricing-grid" aria-label="Plan benefits and limits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p>Build, test and launch your first application.</p>
              <p className="pricing-price">
                {legacy ? <DisplayPrice amount={0} compact /> : <UsdAmount minor={0} />}
              </p>
              <PlanFeatures code="free" allowance={catalog ? units(catalog.free.monthly_event_quota) + " event units / calendar month" : legacy ? undefined : null} />
              <a className="text-link pricing-plan-action" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p>More flexibility without a monthly commitment.</p>
              <p className="pricing-price">
                {catalog ? <><UsdAmount minor={catalog.flex.first_bundle_minor} /> <small>/ first bundle</small></>
                  : legacy ? <><DisplayPrice amount={30} compact /> <small>/ bundle</small></>
                    : <small>See Billing</small>}
              </p>
              <PlanFeatures code="flex" allowance={catalog ? units(catalog.flex.credits_per_bundle) + " prepaid event credits" : legacy ? undefined : null} />
              <a className="text-link pricing-plan-action" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p>More capacity and longer delivery history for growing teams.</p>
              <p className="pricing-price">
                {catalog ? <><UsdAmount minor={catalog.team.amount_minor} /> <small>/ {catalog.team.period_days} days</small></>
                  : legacy ? <><DisplayPrice amount={99} compact /> <small>/ 30 days</small></>
                    : <small>See Billing</small>}
              </p>
              <PlanFeatures code="team" showTeamRenewal={legacy} allowance={catalog ? units(catalog.team.event_quota) + " event units / " + catalog.team.period_days + "-day period" : legacy ? undefined : null} />
              <a className="text-link pricing-plan-action" href="/login">
                Get started with Team →
              </a>
            </article>
          </section>
          <section className="feature" aria-labelledby="resource-comparison-heading">
            <h3 id="resource-comparison-heading">Planned resource limits</h3>
            <p>These are proposed limits for the revised offers, not current workspace entitlements.</p>
            <div style={{ overflowX: "auto" }} tabIndex={0} role="region" aria-label="Planned plan comparison">
              <table style={{ width: "100%", textAlign: "left" }}>
                <caption>Workspace and per-project limits</caption>
                <thead><tr><th scope="col">Resource</th><th scope="col">Free</th><th scope="col">Flex</th><th scope="col">Team</th></tr></thead>
                <tbody>
                  <tr><th colSpan={4} scope="colgroup">Workspace limits</th></tr>
                  <tr><th scope="row">Active projects</th><td>1</td><td>3</td><td>10</td></tr>
                  <tr><th colSpan={4} scope="colgroup">Per-project limits</th></tr>
                  {[
                    ["Active API keys", "3", "10", "25"],
                    ["Active destinations", "3", "10", "25"],
                    ["Active incoming sources", "2", "5", "15"],
                    ["Active routing rules", "5", "25", "100"],
                    ["Reference bindings", "100", "1,000", "10,000"],
                    ["Registration keys", "1", "3", "10"],
                    ["Completed and failed delivery history", "7 days", "30 days", "90 days"],
                  ].map(([label, free, flex, team]) => (
                    <tr key={label}><th scope="row">{label}</th><td>{free}</td><td>{flex}</td><td>{team}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details><summary>ⓘ What are sources, destinations and routes?</summary><p>A source receives incoming webhooks. A destination is an endpoint that receives deliveries. A route determines where incoming events are delivered.</p></details>
            <details><summary>ⓘ What is reference routing?</summary><p>Reference routing uses registered associations to resolve reference values and direct incoming events to the appropriate destination.</p></details>
            <details><summary>ⓘ What is idempotency?</summary><p>Idempotency prevents duplicate event creation when a submission is retried with the same key within the supported deduplication window.</p></details>
          </section>
          <section className="feature" aria-labelledby="event-usage-heading">
            <h3 id="event-usage-heading">Understand your event usage</h3>
            <dl>
              <div><dt>Outbound event to one destination</dt><dd>1 event unit</dd></div>
              <div><dt>Outbound event to five destinations</dt><dd>5 event units</dd></div>
              <div><dt>Distinct accepted incoming webhook, including fan-out</dt><dd>1 event unit</dd></div>
              <div><dt>Automatic retry or idempotent duplicate</dt><dd>0 additional units</dd></div>
              <div><dt>Manual replay of one delivery</dt><dd>1 event unit</dd></div>
            </dl>
          <p className="pricing-footnote">
            <UsageMeteringNote />{" "}
            See our <a href="/billing-policy">billing policy</a> for details.
          </p>
          </section>
          <section className="feature" aria-labelledby="pricing-faq-heading">
            <h3 id="pricing-faq-heading">Pricing questions</h3>
            {[
              ["Do I need a payment method to start?", "No payment is required for the Free plan."],
              ["Do automatic retries use more units?", "Automatic retries and idempotent duplicates consume no additional units."],
              ["What happens when my allowance runs out?", "New intake stops when the applicable allowance is exhausted unless eligible Flex credits remain."],
              ["Does Flex renew automatically?", "Flex is prepaid and has no automatic payment renewal. Unused active credits carry forward."],
              ["What happens to unused Team units?", "Unused Team units expire at the end of the paid period."],
              ["Are incoming and outgoing events counted differently?", "A distinct accepted incoming notification counts once, while outbound fan-out counts one unit per destination."],
              ["Which price will I pay?", "Your verified workspace checkout confirms the available price and allowance in GHS."],
            ].map(([question, answer]) => (
              <details key={question}><summary>{question}</summary><p>{answer}</p></details>
            ))}
            <p>See the <a href="/billing-policy">billing policy</a> for purchase terms and your workspace for current allowances.</p>
          </section>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
