"use client";

import Link from "next/link";
import {
  CAPABILITY_FLAGS,
  FLEX_PACKS,
  type PlanId,
} from "@/lib/billing-catalog";
import { PLAN_COMPARISON_ID } from "@/lib/standard-billing-offers";
import { PlanFeatures, UsageMeteringNote } from "./plan-features";

interface PlanCardConfig {
  code: PlanId;
  eyebrow: string;
  title: string;
  price: string;
  cadence: string;
  allowanceLabel: string;
  cta: string;
  href: string;
  featured?: boolean;
}

const PLAN_CARDS: readonly PlanCardConfig[] = [
  {
    code: "free",
    eyebrow: "FOR DEVELOPERS",
    title: "Free",
    price: "$0",
    cadence: "/ mo",
    allowanceLabel: "50,000 credits / mo",
    cta: "Start for free",
    href: "/login?signup=1",
  },
  {
    code: "flex",
    eyebrow: "PREPAID PACKS",
    title: "Flex",
    price: "$5",
    cadence: " prepaid",
    allowanceLabel: "25,000 credits / pack",
    cta: "View Flex packs",
    href: "/pricing#flex-packs",
  },
  {
    code: "team",
    eyebrow: "FOR TEAMS",
    title: "Team",
    price: "$35",
    cadence: "/ mo",
    allowanceLabel: "250,000 credits / mo",
    cta: "Estimate Team",
    href: "/pricing#team-calculator",
    featured: true,
  },
  {
    code: "custom",
    eyebrow: "ENTERPRISE",
    title: "Custom",
    price: "From $100",
    cadence: "/ mo",
    allowanceLabel: "1,000,000 credits / mo",
    cta: "Configure Custom",
    href: "/pricing#custom-configurator",
  },
] as const;

export function PricingPlans() {
  const flexSummary = FLEX_PACKS.map(
    (pack) => `${pack.credits / 1000}k/$${pack.priceUsd}`,
  ).join(" · ");

  return (
    <section className="section" id="pricing">
      <div className="container">
        <div className="section-intro">
          <span className="eyebrow">PRICING</span>
          <h2>Choose the plan that fits your workspace.</h2>
          <p>
            Start free, buy prepaid Flex packs ({flexSummary}), or scale with
            graduated Team and configurable Custom capacity. Zero surprise
            postpaid overages.
          </p>
        </div>

        {CAPABILITY_FLAGS.checkoutUsesAuthorizedCatalogOnly && (
          <p className="pricing-catalog-note">
            Previewing <code>{CAPABILITY_FLAGS.catalogVersion}</code> catalog.
            Actual checkout remains on the currently authorized catalog until
            billing cutover.
          </p>
        )}

        <section
          id={PLAN_COMPARISON_ID}
          className="feature-grid pricing-grid"
          aria-label="Plan benefits and limits"
        >
          {PLAN_CARDS.map((card) => (
            <article
              key={card.code}
              className={`feature${card.featured ? " featured-price" : ""}`}
            >
              <span className="eyebrow">{card.eyebrow}</span>
              <h3>{card.title}</h3>
              <p className="pricing-price">
                {card.price} <small>{card.cadence}</small>
              </p>
              <PlanFeatures
                code={card.code}
                allowanceLabel={card.allowanceLabel}
              />
              <Link className="text-link" href={card.href}>
                {card.cta} →
              </Link>
            </article>
          ))}
        </section>

        <p className="pricing-footnote">
          Project limits apply per workspace; other resource limits apply per
          project. <UsageMeteringNote /> See our{" "}
          <Link href="/billing-policy">billing policy</Link> for details.
        </p>
      </div>
    </section>
  );
}