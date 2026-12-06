"use client";

import { useEffect, useState } from "react";
import { parsePublicBillingCatalog, type PublicBillingCatalog } from "@/lib/public-billing-catalog";
import { PLAN_COMPARISON_ID } from "@/lib/standard-billing-offers";

import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { PlanFeatures, UsageMeteringNote } from "./plan-features";

export function PricingPlans() {
  const [catalog, setCatalog] = useState<PublicBillingCatalog | null>(null);

  useEffect(() => {
    let controller: AbortController | undefined;
    function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      setCatalog(null);
      void fetch("/api/public-billing-catalog", { cache: "no-store", credentials: "omit", signal })
        .then(async (response) => response.ok ? parsePublicBillingCatalog(await response.json()) : null)
        .then((value) => { if (!signal.aborted) setCatalog(value); })
        .catch(() => {});
    }
    function restore(event: PageTransitionEvent) {
      if (event.persisted) refresh();
    }
    refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("pageshow", restore);
    return () => {
      controller?.abort();
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pageshow", restore);
    };
  }, []);

  return (
    <DisplayCurrencyProvider>
      <section className="section" id="pricing">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">PRICING</span>
            <h2>Choose the plan that fits your workspace.</h2>
            <p>
              Start free, buy credits as you go, or choose Team for a prepaid period.
              No postpaid overage charges.
            </p>
          </div>
          <CurrencyControls />
          <CurrencySettlementNote className="pricing-currency-note" />
          <p className="pricing-catalog-note">
            {catalog
              ? "Standard offers shown. Your workspace’s verified checkout confirms the available price and allowance. Existing purchases keep their terms."
              : "See Billing for verified prices and allowances. Existing purchases keep their terms."}
          </p>
          <section id={PLAN_COMPARISON_ID} className="feature-grid pricing-grid" aria-label="Plan benefits and limits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p className="pricing-price">
                <DisplayPrice amount={0} />
              </p>
              <PlanFeatures code="free" eventQuantity={catalog?.free.monthly_event_quota} />
              <a className="text-link" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                {catalog ? (
                  <><DisplayPrice amount={catalog.flex.amount_minor / 100} /> <small>/ bundle</small></>
                ) : <small>See price in Billing</small>}
              </p>
              <PlanFeatures code="flex" eventQuantity={catalog?.flex.credits_per_purchase} />
              <a className="text-link" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                {catalog ? (
                  <><DisplayPrice amount={catalog.team.amount_minor / 100} /> <small>/ {catalog.team.period_days} days</small></>
                ) : <small>See price in Billing</small>}
              </p>
              <PlanFeatures code="team" eventQuantity={catalog?.team.monthly_event_quota} periodDays={catalog?.team.period_days} />
              <a className="text-link" href="/login">
                Get started with Team →
              </a>
            </article>
          </section>
          <p className="pricing-footnote">
            Project limits apply per workspace; other resource limits apply per project.{" "}
            <UsageMeteringNote />{" "}
            See our <a href="/billing-policy">billing policy</a> for details.
          </p>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
