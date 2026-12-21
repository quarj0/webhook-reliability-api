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
  const currentHref = policyRoutes[title];

  return (
    <PublicShell>
      <main id="main" className="min-h-screen bg-[#09090b] text-zinc-100">
        {/* Hero Header */}
        <section className="relative z-10 border-b border-zinc-800/80 bg-[#0c0c0f] py-12 sm:py-16">
          <div className="mx-auto max-w-5xl px-4 sm:px-6">
            <div className="inline-flex items-center rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-orange-300">
              Policies · Hookstride<span className="text-[#ff8b65]">.</span>
            </div>
            <h1 className="mt-4 text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
              {title}
            </h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-zinc-400 sm:text-base">
              {intro ||
                "Clear terms and practices for using Hookstride's event-delivery services."}
            </p>
            <div className="mt-4 font-mono text-xs text-zinc-500">
              Last updated {lastUpdated}
            </div>
          </div>
        </section>

        {/* Policy Switcher */}
        <div className="border-b border-zinc-800/80 bg-[#09090b]">
          <div className="mx-auto max-w-5xl px-4 py-3.5 sm:px-6">
            <nav
              aria-label="Legal and policy pages"
              className="flex flex-wrap items-center gap-2"
            >
              {policies.map((policy) => {
                const isCurrent = currentHref === policy.href;
                return (
                  <Link
                    key={policy.href}
                    href={policy.href}
                    aria-current={isCurrent ? "page" : undefined}
                    className={`rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors ${
                      isCurrent
                        ? "border-indigo-500 bg-orange-500 text-white"
                        : "border-zinc-800 bg-[#111114] text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
                    }`}
                  >
                    {policy.name}
                  </Link>
                );
              })}
            </nav>
          </div>
        </div>

        {/* Legal Body */}
        <article className="mx-auto max-w-5xl px-4 py-12 sm:px-6">
          <div className="space-y-8 text-sm leading-relaxed text-zinc-300 [&_a]:text-orange-400 [&_a:hover]:text-orange-300 [&_h2]:text-xl [&_h2]:font-semibold [&_h2]:tracking-tight [&_h2]:text-zinc-50 [&_h3]:text-base [&_h3]:font-semibold [&_h3]:text-zinc-100 [&_p+p]:mt-3">
            {children}

            <section
              aria-label="Legal enquiries"
              className="rounded-2xl border border-zinc-800 bg-[#111114] p-6"
            >
              <h2>Questions about these policies?</h2>
              <p className="mt-2 text-zinc-400">
                Send a message through{" "}
                <Link href="/support" className="underline">
                  Hookstride Support
                </Link>
                . Choose billing, security or privacy as appropriate. Never
                include passwords, API keys, recovery codes, or personal data
                from an event payload in your message.
              </p>
            </section>
          </div>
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
    <section
      id={id}
      className="border-b border-zinc-800/70 pb-8 last:border-b-0"
    >
      <h2 className="mb-3">{title}</h2>
      <div className="space-y-3 text-zinc-300">{children}</div>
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
    <div className="space-y-2 rounded-xl border border-zinc-800 bg-[#111114] p-4 text-xs sm:text-sm">
      <p>
        <strong className="text-zinc-100">Service/operator name:</strong> {name}
      </p>
      {businessRegistration && (
        <p>
          <strong className="text-zinc-100">Business registration:</strong>{" "}
          {businessRegistration}
        </p>
      )}
      {dataProtectionRegistration && (
        <p>
          <strong className="text-zinc-100">
            Data protection registration:
          </strong>{" "}
          {dataProtectionRegistration}
        </p>
      )}
      {address && (
        <p>
          <strong className="text-zinc-100">
            Postal address for legal notices:
          </strong>{" "}
          {address}
        </p>
      )}
      {email && (
        <p>
          <strong className="text-zinc-100">Legal and privacy contact:</strong>{" "}
          <a className="underline" href={"mailto:" + email}>
            {email}
          </a>
        </p>
      )}
      <p className="pt-1 text-zinc-400">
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
