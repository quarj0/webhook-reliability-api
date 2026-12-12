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
            <h2>Simple, flexible pricing.</h2>
            <p>
              Build, test and launch with Free, purchase credits as you need them with Flex,
              or choose Team for a prepaid period. No postpaid overage charges.
            </p>
          </div>
          <p className="pricing-catalog-note"><strong>Planned pricing (USD):</strong> Free — 50,000 event units per calendar month; Flex — $2.99 for 25,000 prepaid credits; Team — $16.99 for 250,000 event units per 30 days. These revised offers are not yet active. Current offers are shown below.</p>
          <CurrencyControls compact />
          <p className="pricing-currency-note">All payments are charged in GHS.</p>
          <p className="pricing-catalog-note">
            Standard offers shown. Your workspace’s verified checkout confirms the
            available price and allowance. Existing purchases keep their terms.
          </p>
          <section id="plan-comparison" className="feature-grid pricing-grid" aria-label="Plan benefits and limits">
            <article className="feature">
              <span className="eyebrow">FOR DEVELOPERS</span>
              <h3>Free</h3>
              <p>Build, test and launch your first application.</p>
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
              <p>More flexibility without a monthly commitment.</p>
              <p className="pricing-price">
                <DisplayPrice amount={30} compact /> <small>/ bundle</small>
              </p>
              <PlanFeatures code="flex" />
              <a className="text-link pricing-plan-action" href="/login">
                Get started with Flex →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p>More capacity and longer delivery history for growing teams.</p>
              <p className="pricing-price">
                <DisplayPrice amount={99} compact /> <small>/ 30 days</small>
              </p>
              <PlanFeatures code="team" />
              <a className="text-link pricing-plan-action" href="/login">
                Get started with Team →
              </a>
            </article>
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
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
