import type { Metadata } from "next";
import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { PublicShell } from "@/components/public-shell";
import { WebhookToolsWorkbench } from "@/components/webhook-tools-workbench";

export const metadata: Metadata = publicMetadata(
  "Webhook Developer Tools — HMAC Verifier & Backoff Calculator",
  "Free browser-side webhook utilities: verify HMAC-SHA256 signatures, model retry and DLQ schedules, and build idempotent Hookstride v2 requests.",
  "/tools",
);

export default function ToolsPage() {
  return (
    <PublicShell>
      <main id="main" className="min-h-screen bg-[#09090b] text-zinc-100">
        <section className="border-b border-zinc-800/80 bg-[#0c0c0f] py-14">
          <div className="mx-auto flex max-w-6xl flex-col justify-between gap-6 px-6 lg:flex-row lg:items-end">
            <div className="space-y-3">
              <div className="inline-flex items-center rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-orange-300">
                Developer Utilities · Local Execution
              </div>
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
                Webhook debugging tools
              </h1>
              <p className="max-w-2xl text-sm leading-relaxed text-zinc-400">
                Verify signatures against raw payloads, calculate exponential
                backoff before DLQ routing, and generate idempotent v2 intake
                requests without leaving the browser. Use synthetic samples and disposable secrets only.
              </p>
            </div>
            <div className="flex items-center gap-3">
              <Link
                href="/docs/reference"
                className="rounded-lg border border-zinc-800 bg-[#111114] px-3.5 py-2 text-xs font-medium text-zinc-200 hover:border-zinc-700"
              >
                API reference →
              </Link>
              <Link
                href="/login?signup=1"
                className="rounded-lg bg-orange-500 px-3.5 py-2 text-xs font-medium text-white hover:bg-orange-400"
              >
                Start free →
              </Link>
            </div>
          </div>
        </section>

        <section className="mx-auto max-w-6xl px-6 py-12">
          <WebhookToolsWorkbench />
        </section>
      </main>
    </PublicShell>
  );
}