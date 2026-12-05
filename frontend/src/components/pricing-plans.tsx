"use client";

import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import {
  PlanComparison,
  PlanFeatures,
  SharedPlanBenefits,
  UsageMeteringNote,
} from "./plan-features";
import { standardBillingOffers } from "@/lib/standard-billing-offers";

export function PricingPlans() {
  return (
    <DisplayCurrencyProvider>
      <section className="section" id="pricing">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">PRICING</span>
            <h2>Choose the plan that fits your workspace.</h2>
            <p>
              Start free or purchase prepaid access or credits. Team supports
              optional automatic renewal. No postpaid overage charges.
            </p>
          </div>
          <CurrencyControls />
          <CurrencySettlementNote className="pricing-currency-note" />
          <p className="pricing-catalog-note">
            Standard offers shown. Your workspace’s verified checkout confirms the
            available price and allowance. Existing purchases keep their terms.
          </p>
          <SharedPlanBenefits />
          <div className="feature-grid pricing-grid" aria-label="Plan-specific benefits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p className="pricing-price">
                <DisplayPrice amount={0} />
              </p>
              <p className="pricing-plan-summary">A monthly allowance for one project.</p>
              <PlanFeatures code="free" />
              <a className="text-link" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                <DisplayPrice amount={standardBillingOffers.team.amount} /> <small>/ 30 days</small>
              </p>
              <p className="pricing-plan-summary">A fixed allowance for each prepaid period.</p>
              <PlanFeatures code="team" />
              <a className="text-link" href="/login">
                Get started with Team →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                <DisplayPrice amount={standardBillingOffers.flex.amount} /> <small>/ bundle</small>
              </p>
              <p className="pricing-plan-summary">Buy event credits as you need them.</p>
              <PlanFeatures code="flex" />
              <a className="text-link" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
          </div>
          <PlanComparison />
          <p className="pricing-footnote">
            <UsageMeteringNote />{" "}
            See our <a href="/billing-policy">billing policy</a> for details.
          </p>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
