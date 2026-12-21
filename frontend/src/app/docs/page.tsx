import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, ExternalLink, ShieldCheck } from "lucide-react";
import { publicMetadata } from "@/lib/public-metadata";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { djangoDocsExamples } from "@/data/django-docs-examples";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";
import { DocsWorkbench } from "@/components/docs-workbench";
import { ReferenceContent } from "@/components/docs-reference-content";
import { LanguageSdkExamples } from "@/components/language-sdk-examples";

export const metadata: Metadata = publicMetadata(
  "Developer documentation",
  "Hookstride documentation for signed webhook event delivery, retries, security and project setup.",
  "/docs",
);

function productionExample(id: keyof typeof djangoDocsExamples, baseUrl: string) {
  return djangoDocsExamples[id].replaceAll("__HOOKSTRIDE_BASE_URL__", baseUrl);
}

const API_SCOPES = [
  ["events:write", "Send webhook events"],
  ["events:read", "Read events and delivery history"],
  ["events:replay", "Replay failed or historical events"],
  ["destinations:read", "View destinations"],
  ["destinations:write", "Create and update destinations"],
  ["sources:read", "View inbound sources"],
  ["sources:write", "Create and update inbound sources"],
  ["routes:read", "View routing rules"],
  ["routes:write", "Manage routing rules and bindings"],
  ["metrics:read", "View delivery and intake metrics"],
  ["alerts:read", "View alerts"],
  ["alerts:write", "Manage alerts"],
  ["usage:read", "View project and quota usage"],
] as const;

export default async function DocsPage() {
  const baseUrl = await docsApiBaseUrl();

  return (
    <DocsShell reference>
      <main id="main" className="max-w-5xl space-y-16">
        {/* Hero */}
        <section id="overview" className="space-y-6 scroll-mt-24">
          <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/25 bg-orange-500/10 px-3 py-1 font-mono text-[11px] text-orange-300">
            Developer Documentation
          </div>
          <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
            Every event. <span className="text-orange-400">Accounted for.</span>
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-zinc-400 sm:text-base">
            Send an event with one API request or verify incoming webhooks from 100+ live
            sources. Hookstride persists accepted events, signs outgoing requests with
            HMAC-SHA256, retries eligible failures, and records every attempt.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Link
              href="/login?signup=1"
              className="inline-flex items-center gap-1.5 rounded-lg bg-orange-500 px-4 py-2 text-xs font-medium text-white hover:bg-orange-400"
            >
              Create free account <ArrowRight className="h-3.5 w-3.5" />
            </Link>
            <Link
              href="/docs/reference"
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-[#111113] px-4 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-900"
            >
              API Reference <ExternalLink className="h-3.5 w-3.5 text-zinc-400" />
            </Link>
          </div>
          <div className="inline-flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800 bg-[#111113] px-4 py-2.5">
            <span className="font-mono text-[10px] uppercase text-zinc-500">Base URL</span>
            <code className="font-mono text-xs text-emerald-300">{baseUrl}</code>
          </div>
        </section>

        <DocsWorkbench baseUrl={baseUrl} />

        {/* Concepts */}
        <section id="concepts" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            What is Hookstride?
          </h2>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {[
              ["Your backend", "Commits state and submits the event with an Idempotency-Key."],
              ["Hookstride", "Persists durably, signs with HMAC-SHA256, retries, and logs attempts."],
              ["Receiver", "Verifies the raw body signature and handles duplicates safely."],
            ].map(([title, desc]) => (
              <div key={title} className="rounded-xl border border-zinc-800/90 bg-[#111113] p-4">
                <h3 className="text-sm font-semibold text-zinc-100">{title}</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">{desc}</p>
              </div>
            ))}
          </div>
        </section>

        {/* CLI & Console */}
        <section id="cli-console" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            CLI &amp; interactive console
          </h2>
          <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#111113]">
            <div className="border-b border-zinc-800 bg-[#0c0c0e] px-4 py-2 font-mono text-[11px] text-zinc-400">
              Install from PyPI &amp; authenticate with a Control token
            </div>
            <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-emerald-300">
              <code>{`uv tool install hookstride-cli
export HOOKSTRIDE_CONTROL_TOKEN="your_control_token"
hookstride --env production projects list
hookstride --env production events list`}</code>
            </pre>
          </div>
        </section>

        {/* Language SDKs */}
        <section id="language-sdks" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            Language SDKs
          </h2>
          <p className="text-xs text-zinc-400">
            Clone <code className="font-mono text-zinc-200">quarj0/hookstride-sdks</code> once for source-installed SDKs.
          </p>
          <LanguageSdkExamples />
        </section>

        {/* Authentication & Scopes */}
        <section id="authentication" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            Authentication &amp; API key scopes
          </h2>
          <p className="text-xs leading-relaxed text-zinc-400">
            Send events with a project API key (<code className="font-mono text-orange-300">whrk_...</code>).
            Administrative <code className="font-mono text-orange-300">/control/v2/</code> routes use a separate short-lived control token.
          </p>
          <div id="api-key-scopes" className="overflow-x-auto rounded-xl border border-zinc-800/90 bg-[#111113] scroll-mt-24">
            <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
              <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-4 py-2.5">Scope</th>
                  <th className="px-4 py-2.5">Display name</th>
                  <th className="px-4 py-2.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60">
                {API_SCOPES.map(([scope, label]) => (
                  <tr key={scope}>
                    <td className="px-4 py-2 font-mono text-orange-300">{scope}</td>
                    <td className="px-4 py-2 text-zinc-300">{label}</td>
                    <td className="px-4 py-2 font-mono text-[10px] text-zinc-500">Catalog only</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* Security & Retries */}
        <section id="webhook-security" className="space-y-4 scroll-mt-24">
          <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
            Signing &amp; automatic retries
          </h2>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="space-y-2 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                Verify every payload
              </div>
              <pre className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 font-mono text-[11px] text-orange-300">
                <code>v1 = HMAC_SHA256(secret, timestamp + &quot;.&quot; + raw_body)</code>
              </pre>
            </div>
            <div className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5">
              <div className="text-sm font-semibold text-zinc-100">Default retry schedule</div>
              <div className="flex flex-wrap gap-2 font-mono text-xs">
                {["30s", "2m", "10m", "1h", "6h", "DLQ"].map((step) => (
                  <span key={step} className="rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 text-zinc-300">
                    {step}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </section>

        {/* Embedded Reference */}
        <ReferenceContent baseUrl={baseUrl} embedded />

        <DocsFooter />
      </main>
    </DocsShell>
  );
}
