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
            <h2>Choose the plan that fits your workspace.</h2>
            <p>
              Start free, buy credits as you go, or choose Team for a prepaid period.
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
          <p className="pricing-footnote">
            <UsageMeteringNote />{" "}
            See our <a href="/billing-policy">billing policy</a> for details.
          </p>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
