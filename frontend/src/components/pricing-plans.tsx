"use client";

import {
  CurrencyControls,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { PlanFeatures } from "./plan-features";

export function PricingPlans() {
  return (
    <DisplayCurrencyProvider>
      <section className="section" id="pricing">
        <div className="container">
          <div className="section-intro">
            <span className="eyebrow">PRICING</span>
            <h2>Choose the plan that fits your workspace.</h2>
            <p>
              Start with Free or purchase prepaid access or credits. No automatic
              renewal or postpaid overage charges.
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
              <p>
                1,000 accepted events per workspace each calendar month. One
                project, no team invitations, and 7 days of terminal delivery history.
              </p>
              <a className="text-link" href="/login">
                Start for free →
              </a>
            </article>
            <article className="feature featured-price">
              <span className="eyebrow">FOR TEAMS</span>
              <h3>Team</h3>
              <p className="pricing-price">
                <DisplayPrice amount={99} /> <small>/ 30 days</small>
              </p>
              <p>
                100,000 events per workspace each calendar month during prepaid
                access. Additional projects, team invitations, and 90 days of
                terminal delivery history.
              </p>
              <a className="text-link" href="/login">
                Get started with Team →
              </a>
            </article>
            <article className="feature">
              <span className="eyebrow">PREPAID USAGE-BASED</span>
              <h3>Flex</h3>
              <p className="pricing-price">
                <DisplayPrice amount={30} /> <small>/ 10,000 events</small>
              </p>
              <p>
                Prepaid credits shared across your workspace. No monthly reset;
                unused active credits roll forward. Additional projects, team invitations, and 30 days
                of terminal delivery history.
              </p>
              <a className="text-link" href="/login">
                Buy credits in your workspace →
              </a>
            </article>
          </div>
          <PlanFeatures />
          <p className="pricing-footnote">
            New outbound events and manual replays consume one unit each; outbound
            fan-out consumes one per destination. A distinct accepted incoming
            notification consumes one unit even when routed to several
            destinations. Automatic retries and idempotent duplicates consume
            no additional units. Monthly limits stop new intake when exhausted
            unless eligible Flex credits are available. See our{" "}
            <a href="/billing-policy">billing policy</a> for details.
          </p>
        </div>
      </section>
    </DisplayCurrencyProvider>
  );
}
