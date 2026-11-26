"use client";

import { CurrencyControls, DisplayCurrencyProvider, DisplayPrice } from "./display-currency";
import { PlanFeatures } from "./plan-features";

export function PricingPlans() {
  return <DisplayCurrencyProvider>
        <section className="section" id="pricing">
          <div className="container">
            <div className="section-intro">
              <span className="eyebrow">PRICING</span>
              <h2>Start free. Pay only as you grow.</h2>
              <p>
                Simple prepaid plans. No automatic recurring
                charges or surprise overage bills.
              </p>
            </div>
            <CurrencyControls />
            <div className="feature-grid pricing-grid">
              <article className="feature">
                <span className="eyebrow">FOR DEVELOPERS</span>
                <h3>Free</h3>
                <p className="pricing-price"><DisplayPrice amount={0} /></p>
                <p>
                  1,000 accepted events per workspace each calendar month.
                  One project, no team invitations, and 7 days of delivery logs.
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
                  100,000 events per workspace each calendar month during prepaid access.
                  Additional projects, team invitations, and 90 days of delivery logs.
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
                  Prepaid credits shared across your workspace. Unused credits roll forward.
                  Additional projects, team invitations, and 30 days of delivery logs.
                </p>
                <a className="text-link" href="/login">
                  Buy credits in your workspace →
                </a>
              </article>
            </div>
            <PlanFeatures />
            <p className="pricing-footnote">
              Each accepted event is counted once. Automatic retries and
              idempotent duplicates are not charged again; manual replays count.
              See{" "}
              <a href="/terms">service terms</a> for refunds, billing and
              fair-use conditions.
            </p>
          </div>
        </section>
  </DisplayCurrencyProvider>;
}
