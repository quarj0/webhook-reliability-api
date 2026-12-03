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
              Start free or purchase prepaid access or credits. Team supports
              optional automatic renewal. No postpaid overage charges.
            </p>
          </div>
          <CurrencyControls />
          <div className="feature-grid pricing-grid">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p className="pricing-price">
                <DisplayPrice amount={0} />
              </p>
              <PlanFeatures code="free" />
              <a className="text-link" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                <DisplayPrice amount={199} /> <small>/ 30 days</small>
              </p>
              <PlanFeatures code="team" />
              <a className="text-link" href="/login">
                Get started with Team →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                <DisplayPrice amount={30} /> <small>/ bundle</small>
              </p>
              <PlanFeatures code="flex" />
              <a className="text-link" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
          </div>
          <p className="pricing-footnote">
            <UsageMeteringNote />{" "}
            See our <a href="/billing-policy">billing policy</a> for details.
          </p>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
