"use client";


import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./public-pricing-currency";
import { PlanFeatures, UsageMeteringNote } from "./public-plan-features";

export function PricingPlans() {
  return (
    <DisplayCurrencyProvider usdList>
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
          <CurrencyControls usdList />
          <CurrencySettlementNote className="pricing-currency-note" />
          <p className="pricing-catalog-note">
            Revised plan offers shown. Until the rollout is complete, your workspace’s verified checkout shows the currently available prices and allowances. Existing purchases keep their terms.
          </p>
          <section id="plan-comparison" className="feature-grid pricing-grid" aria-label="Plan benefits and limits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p className="pricing-price">
                <DisplayPrice amount={0} usdList />
              </p>
              <PlanFeatures code="free" eventQuantity={50_000} />
              <a className="text-link pricing-plan-action" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                <DisplayPrice amount={2.99} usdList /> <small>/ bundle</small>
              </p>
              <PlanFeatures code="flex" eventQuantity={25_000} />
              <a className="text-link pricing-plan-action" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                <DisplayPrice amount={16.99} usdList /> <small>/ 30 days</small>
              </p>
              <PlanFeatures code="team" eventQuantity={250_000} periodDays={30} />
              <a className="text-link pricing-plan-action" href="/login">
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
