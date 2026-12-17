"use client";

import { useEffect, useState } from "react";
import { DEV_USD_LIST_CENTS, parsePublicBillingCatalog, requestsDevUsdList, type PublicBillingCatalog } from "@/lib/public-billing-catalog";
import { PLAN_COMPARISON_ID } from "@/lib/standard-billing-offers";

import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { PlanFeatures, UsageMeteringNote } from "./plan-features";
import "./public-flex-estimator.css";

export function PricingPlans() {
  const [catalog, setCatalog] = useState<{
    offers: PublicBillingCatalog;
    devUsd: boolean;
  } | null>(null);
  const [quantity, setQuantity] = useState(1);
  const offers = catalog?.offers;
  const flex = offers?.flex;
  const maxBundles = flex
    ? Math.min(20, Math.floor(2147483647 / flex.amount_minor), Math.floor(2147483647 / flex.credits_per_purchase))
    : 0;
  const bundles = Math.max(1, Math.min(quantity, maxBundles));
  const devUsd = catalog?.devUsd ?? false;
  const displayAmount = (plan: "flex" | "team") =>
    (devUsd ? DEV_USD_LIST_CENTS[plan] : offers?.[plan].amount_minor ?? 0) / 100;

  useEffect(() => {
    let controller: AbortController | undefined;
    function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      setCatalog(null);
      void fetch("/api/public-billing-catalog", { cache: "no-store", credentials: "omit", signal })
        .then(async (response) => {
          if (!response.ok) return null;
          const raw: unknown = await response.json();
          const offers = parsePublicBillingCatalog(raw);
          return offers ? { offers, devUsd: requestsDevUsdList(raw) } : null;
        })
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
    <DisplayCurrencyProvider usdList={devUsd}>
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
          <CurrencyControls usdList={devUsd} />
          <CurrencySettlementNote className="pricing-currency-note" />
          <p className="pricing-catalog-note">
            {devUsd
              ? "Sandbox list prices. Billing confirms the exact amount in GHS for a test payment."
              : catalog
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
              <PlanFeatures code="free" eventQuantity={offers?.free.monthly_event_quota} />
              <a className="text-link" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                {catalog ? (
                  <><DisplayPrice amount={displayAmount("flex")} usdList={devUsd} /> <small>/ bundle</small></>
                ) : <small>See price in Billing</small>}
              </p>
              <PlanFeatures code="flex" eventQuantity={offers?.flex.credits_per_purchase} />
              <a className="text-link" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                {catalog ? (
                  <><DisplayPrice amount={displayAmount("team")} usdList={devUsd} /> <small>/ {catalog.offers.team.period_days} days</small></>
                ) : <small>See price in Billing</small>}
              </p>
              <PlanFeatures code="team" eventQuantity={offers?.team.monthly_event_quota} periodDays={offers?.team.period_days} />
              <a className="text-link" href="/login">
                Get started with Team →
              </a>
            </article>
          </section>
          <section className="feature public-flex-estimator" aria-labelledby="flex-estimator-title">
            <h3 id="flex-estimator-title">Estimate your Flex credits</h3>
            {flex && maxBundles > 0 ? (
              <>
                <label>Credit bundles
                  <select value={bundles} onChange={(event) => setQuantity(Number(event.currentTarget.value))}>
                    {Array.from({ length: maxBundles }, (_, index) => index + 1).map((count) => (
                      <option key={count} value={count}>{count}</option>
                    ))}
                  </select>
                </label>
                <dl aria-live="polite">
                  <div><dt>Total credits</dt><dd>{(bundles * flex.credits_per_purchase).toLocaleString("en-US")}</dd></div>
                  <div><dt>Estimated total</dt><dd><DisplayPrice amount={displayAmount("flex") * bundles} usdList={devUsd} /></dd></div>
                  <div><dt>Per 1,000 credits</dt><dd><DisplayPrice amount={displayAmount("flex") * 1000 / flex.credits_per_purchase} usdList={devUsd} /></dd></div>
                </dl>
                <p>The current bundle rate stays the same at every quantity. Your workspace confirms the final price in GHS before payment.</p>
              </>
            ) : <p>Pricing is unavailable here. Open Billing for a verified quote.</p>}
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
