import Link from "next/link";
import type { ReactNode } from "react";

import { PublicShell } from "@/components/public-shell";

export const LEGAL_LAST_UPDATED = "3 November 2026";

const policyRoutes: Record<string, string> = {
  "Terms of Service": "/terms",
  "Privacy Policy": "/privacy",
  "Billing and Refund Policy": "/billing-policy",
  "Acceptable Use Policy": "/acceptable-use",
  "Cookie and Storage Policy": "/cookies",
  "Data Processing Addendum": "/data-processing",
  "Service Providers and Subprocessors": "/subprocessors",
  "Security and Vulnerability Reporting": "/security-policy",
};

const policies = [
  { href: "/terms", name: "Terms" },
  { href: "/privacy", name: "Privacy" },
  { href: "/billing-policy", name: "Billing & refunds" },
  { href: "/acceptable-use", name: "Acceptable use" },
  { href: "/cookies", name: "Cookies & storage" },
  { href: "/data-processing", name: "Data processing" },
  { href: "/subprocessors", name: "Service providers" },
  { href: "/security-policy", name: "Security" },
];

export function LegalShell({
  title,
  intro,
  children,
  lastUpdated = LEGAL_LAST_UPDATED,
}: {
  title: string;
  intro?: string;
  children: ReactNode;
  lastUpdated?: string;
}) {
  return (
    <PublicShell>
      <main id="main">
        <section className="page-hero">
          <div className="container narrow">
            <span className="eyebrow">POLICIES · HOOKSTRIDE</span>
            <h1>{title}</h1>
            <p>
              {intro ||
                "Clear terms and practices for using Hookstride's event-delivery services."}
            </p>
            <span className="updated">Last updated {lastUpdated}</span>
          </div>
        </section>
        <div className="container narrow">
          <nav aria-label="Legal and policy pages" className="explainer-jump">
            {policies.map((policy) => (
              <Link
                key={policy.href}
                href={policy.href}
                aria-current={
                  policyRoutes[title] === policy.href ? "page" : undefined
                }
              >
                {policy.name}
              </Link>
            ))}
          </nav>
        </div>
        <article className="container narrow page-copy py-16">
          {children}
          <section aria-label="Legal enquiries">
            <h2>Questions about these policies?</h2>
            <p>
              Send a message through{" "}
              <Link href="/support" className="underline">
                Hookstride Support
              </Link>
              . Choose billing, security or privacy as appropriate. Never
              include passwords, API keys, recovery codes, or personal data from
              an event payload in your message.
            </p>
          </section>
        </article>
      </main>
    </PublicShell>
  );
}

export function LegalSection({
  title,
  id,
  children,
}: {
  title: string;
  id?: string;
  children: ReactNode;
}) {
  return (
    <section id={id}>
      <h2>{title}</h2>
      <div>{children}</div>
    </section>
  );
}

/** Public operator details are configured only from verified business information. */
export function LegalOperatorDetails() {
  const name =
    process.env.NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NAME?.trim() || "Hookstride";
  const address =
    process.env.NEXT_PUBLIC_HOOKSTRIDE_LEGAL_POSTAL_ADDRESS?.trim();
  const email = process.env.NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NOTICE_EMAIL?.trim();
  const businessRegistration =
    process.env.NEXT_PUBLIC_HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER?.trim();
  const dataProtectionRegistration =
    process.env.NEXT_PUBLIC_HOOKSTRIDE_DPC_REGISTRATION_NUMBER?.trim();
  return (
    <div>
      <p>
        <strong>Service/operator name:</strong> {name}
      </p>
      {businessRegistration && (
        <p>
          <strong>Business registration:</strong> {businessRegistration}
        </p>
      )}
      {dataProtectionRegistration && (
        <p>
          <strong>Data protection registration:</strong>{" "}
          {dataProtectionRegistration}
        </p>
      )}
      {address && (
        <p>
          <strong>Postal address for legal notices:</strong> {address}
        </p>
      )}
      {email && (
        <p>
          <strong>Legal and privacy contact:</strong>{" "}
          <a className="underline" href={"mailto:" + email}>
            {email}
          </a>
        </p>
      )}
      <p>
        For formal notices, privacy requests or the verified registered
        particulars of the contracting operator,{" "}
        <Link href="/support?topic=privacy#send-message" className="underline">
          contact us here
        </Link>
        . If your order or invoice identifies a contracting legal entity, that
        entity is the service provider under the applicable transaction.
      </p>
    </div>
  );
}
