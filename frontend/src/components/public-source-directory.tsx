"use client";

import Link from "next/link";
import { useState } from "react";

const sources = [
  ["Stripe", "Payments"],
  ["Paystack", "Payments"],
  ["PayPal", "Payments"],
  ["Paddle", "Payments"],
  ["Flutterwave", "Payments"],
  ["Adyen", "Payments"],
  ["Shopify", "E-commerce"],
  ["WooCommerce", "E-commerce"],
  ["BigCommerce", "E-commerce"],
  ["Medusa", "E-commerce"],
  ["GitHub", "DevOps"],
  ["GitLab", "DevOps"],
  ["Linear", "DevOps"],
  ["Vercel", "DevOps"],
  ["Sentry", "DevOps"],
  ["Twilio", "Messaging"],
  ["Slack", "Messaging"],
  ["Resend", "Messaging"],
  ["Postmark", "Messaging"],
  ["HubSpot", "CRM"],
  ["Salesforce", "CRM"],
  ["Intercom", "CRM"],
  ["Clerk", "Auth"],
  ["Auth0", "Auth"]
] as const;
const categories = ["All", "Payments", "E-commerce", "DevOps", "Messaging", "CRM", "Auth"] as const;
const native = new Set<string>(["Stripe", "Paystack", "GitHub"]);

export function PublicSourceDirectory() {
  const [category, setCategory] = useState<(typeof categories)[number]>("All");
  const shown = sources.filter(([, group]) => category === "All" || group === category);

  return (
    <section className="integration-section" aria-labelledby="source-directory-title">
      <h2 id="source-directory-title">20+ Supported Webhook Sources</h2>
      <p>Pre-built signature verification for popular developer and commerce platforms where available. For other providers, verify the incoming event in your application before forwarding it through Hookstride.</p>
      <div className="public-source-filters" role="group" aria-label="Filter sources by category">
        {categories.map((option) => (
          <button className="button button-outline" type="button" key={option}
            aria-pressed={category === option} onClick={() => setCategory(option)}>{option}</button>
        ))}
      </div>
      <p className="sr-only" role="status">{shown.length} sources shown</p>
      <ul className="public-source-grid">
        {shown.map(([name, group]) => {
          const direct = native.has(name) || name === "Shopify";
          return (
            <li key={name}>
              <p className="eyebrow">{group}</p>
              <h3>{name}</h3>
              <p>{name === "Shopify" ? "Native verification on eligible projects"
                : direct ? "Native signature verification" : "Verify in your app, then forward"}</p>
              <Link href={direct ? "#providers-title" : "/docs#quickstart"}
                aria-label={direct ? name + " native setup" : "Forward " + name + " events"}>
                {direct ? "Native setup" : "Forwarding guide"} →
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
