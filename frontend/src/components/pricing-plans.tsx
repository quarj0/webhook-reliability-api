"use client";

import {
  CurrencyControls,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { PlanFeatures, UsageMeteringNote } from "./plan-features";

export function PricingPlans() {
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
          <p className="pricing-catalog-note" aria-label="Upcoming USD pricing">
            <strong>Upcoming USD pricing:</strong> Flex from <strong>$2.99 per bundle</strong>{" "}
            and Team at <strong>$16.99 per 30 days</strong>. These prices are not yet available at checkout.
          </p>
          <CurrencyControls compact />
          <p className="pricing-currency-note">All payments are charged in GHS.</p>
          <p className="pricing-catalog-note">
            The cards below show current offers. Your workspace’s checkout confirms
            your price and allowance. Existing purchases keep their terms.
          </p>
          <section id="plan-comparison" className="feature-grid pricing-grid" aria-label="Plan benefits and limits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p className="pricing-price">
                <DisplayPrice amount={0} compact />
              </p>
              <PlanFeatures code="free" />
              <a className="text-link pricing-plan-action" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                <DisplayPrice amount={30} compact /> <small>/ bundle</small>
              </p>
              <PlanFeatures code="flex" />
              <a className="text-link pricing-plan-action" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                <DisplayPrice amount={99} compact /> <small>/ 30 days</small>
              </p>
              <PlanFeatures code="team" />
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
