import type { Metadata } from "next";
import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { PublicShell } from "@/components/public-shell";
import { SupportContactForm } from "@/components/support-contact-form";

export const metadata: Metadata = publicMetadata(
  "Contact Hookstride — Developer Support",
  "Contact Hookstride about webhook integrations, account access, billing, security, and privacy.",
  "/support",
);

type SupportPageProps = { searchParams: Promise<{ topic?: string }> };

const CHANNELS = [
  {
    code: "01",
    title: "API & delivery routing",
    copy: "Destinations, payload formats, HMAC-SHA256 signing, retries, DLQ replay, and delivery history.",
    href: "/docs#quickstart",
    cta: "Read integration docs →",
  },
  {
    code: "02",
    title: "Accounts & billing",
    copy: "Workspace access, prepaid credits, Team renewals, Custom configurations, invoices and account recovery.",
    href: "#send-message",
    cta: "Open support form →",
  },
  {
    code: "03",
    title: "Security & privacy",
    copy: "Vulnerability disclosures, key rotation guidance, retention schedules, and DPA inquiries.",
    href: "/security-policy",
    cta: "Security reporting policy →",
  },
] as const;

const RESOURCES = [
  { href: "/docs#payload-transformation", label: "Understand payload formats" },
  { href: "/how-it-works", label: "How Hookstride routes events" },
  { href: "/tools", label: "HMAC verifier & backoff calculator" },
  { href: "/docs#receive-webhooks", label: "Build a webhook receiver" },
  { href: "/docs#provider-credentials", label: "Where API keys belong" },
  { href: "/docs/cli", label: "CLI & console" },
  { href: "/docs/sdks", label: "Language SDKs" },
  { href: "/terms", label: "Terms of Service" },
  { href: "/billing-policy", label: "Billing & refunds" },
  { href: "/security-policy", label: "Report a vulnerability" },
] as const;

export default async function SupportPage({ searchParams }: SupportPageProps) {
  const { topic } = await searchParams;
  const supportEmail = process.env.NEXT_PUBLIC_HOOKSTRIDE_SUPPORT_EMAIL?.trim();

  return (
    <PublicShell>
      <main id="main" className="min-h-screen bg-[#09090b] text-zinc-100">
        <section className="border-b border-zinc-800/80 bg-[#0c0c0f] py-14 sm:py-20">
          <div className="mx-auto grid max-w-6xl grid-cols-1 gap-8 px-6 lg:grid-cols-12 lg:items-start">
            <div className="space-y-5 lg:col-span-7">
              <div className="inline-flex items-center gap-2 rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-orange-300">
                Contact Hookstride
              </div>
              <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
                Keep events moving.
                <br />
                <span className="text-orange-400">Escalate with context.</span>
              </h1>
              <p className="max-w-xl text-sm leading-relaxed text-zinc-400 sm:text-base">
                Get help with webhook delivery incidents, account access, billing, and security. Ask the support assistant for diagnostics or submit a ticket; our team can follow up with the relevant details.
              </p>
              <div className="flex flex-wrap items-center gap-3 pt-1">
                <a
                  href="#send-message"
                  className="inline-flex items-center gap-2 rounded-lg bg-orange-500 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-orange-400"
                >
                  Send a message <span aria-hidden="true">↗</span>
                </a>
                <Link
                  href="/docs"
                  className="inline-flex items-center gap-2 rounded-lg border border-zinc-800 bg-[#111114] px-4 py-2.5 text-sm font-medium text-zinc-200 transition-colors hover:border-zinc-700"
                >
                  Explore API docs →
                </Link>
              </div>
            </div>

            <aside className="rounded-2xl border border-zinc-800 bg-[#111114] p-6 lg:col-span-5">
              <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                Before you submit
              </div>
              <h2 className="mt-2 text-lg font-semibold text-zinc-50">
                Details that speed up triage
              </h2>
              <ul className="mt-4 space-y-2.5 text-xs leading-relaxed text-zinc-300">
                <li className="rounded-lg border border-zinc-800/80 bg-[#09090b] px-3 py-2">
                  Project name, event ID, destination UUID, and last HTTP status.
                </li>
                <li className="rounded-lg border border-zinc-800/80 bg-[#09090b] px-3 py-2">
                  Approximate UTC window and whether the issue hit outbound or
                  inbound intake.
                </li>
                <li className="rounded-lg border border-zinc-800/80 bg-[#09090b] px-3 py-2">
                  Leave out passwords, API keys, signing secrets, OTP codes, or raw
                  customer PII.
                </li>
              </ul>
              <p className="mt-4 border-t border-zinc-800/80 pt-3 font-mono text-[11px] text-zinc-400">
                Ownership verification is required before account or MFA recovery.
              </p>
            </aside>
          </div>
        </section>

        <section className="mx-auto max-w-6xl space-y-12 px-6 py-14">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {CHANNELS.map((channel) => (
              <article
                key={channel.code}
                className="flex flex-col justify-between rounded-2xl border border-zinc-800 bg-[#111114] p-6"
              >
                <div className="space-y-2.5">
                  <span className="inline-flex rounded-md border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-[11px] text-orange-300">
                    {channel.code}
                  </span>
                  <h2 className="text-lg font-semibold text-zinc-50">
                    {channel.title}
                  </h2>
                  <p className="text-sm leading-relaxed text-zinc-400">
                    {channel.copy}
                  </p>
                </div>
                <Link
                  href={channel.href}
                  className="mt-5 inline-flex items-center font-mono text-xs text-orange-400 transition-colors hover:text-orange-300"
                >
                  {channel.cta}
                </Link>
              </article>
            ))}
          </div>

          <div
            id="send-message"
            className="grid scroll-mt-24 grid-cols-1 gap-8 lg:grid-cols-12"
          >
            <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6 sm:p-8 lg:col-span-7">
              <SupportContactForm
                initialTopic={topic === "mfa-recovery" ? "account" : topic === "api" ? "integration" : topic}
              />
            </div>

            <aside className="space-y-5 lg:col-span-5">
              <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
                <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                  Direct channel
                </div>
                <h2 className="mt-2 text-lg font-semibold text-zinc-50">
                  Support desk
                </h2>
                {supportEmail ? (
                  <>
                    <p className="mt-2 text-sm text-zinc-400">
                      Use the form to receive a trackable support ticket and a verification link. For general enquiries, contact our support mailbox.
                    </p>
                    <a
                      href={"mailto:" + supportEmail}
                      className="mt-4 inline-flex items-center gap-1.5 font-mono text-sm text-orange-300 underline underline-offset-4 hover:text-orange-200"
                    >
                      {supportEmail} ↗
                    </a>
                  </>
                ) : (
                  <>
                    <p className="mt-2 text-sm text-zinc-400">
                      Submit through the form to generate a trackable ticket
                      reference and guest verification link.
                    </p>
                    <a
                      href="#send-message"
                      className="mt-4 inline-flex items-center gap-1.5 font-mono text-sm text-orange-300 underline underline-offset-4 hover:text-orange-200"
                    >
                      Open ticket form ↗
                    </a>
                  </>
                )}
              </div>

              <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
                <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                  Helpful resources
                </div>
                <h2 className="mt-2 text-lg font-semibold text-zinc-50">
                  Self-serve references
                </h2>
                <ul className="mt-4 divide-y divide-zinc-800/80 text-sm">
                  {RESOURCES.map((item) => (
                    <li key={item.href}>
                      <Link
                        href={item.href}
                        className="flex items-center justify-between py-2.5 text-zinc-300 transition-colors hover:text-orange-300"
                      >
                        <span>{item.label}</span>
                        <span aria-hidden="true" className="font-mono text-xs">
                          ↗
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </div>
            </aside>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}