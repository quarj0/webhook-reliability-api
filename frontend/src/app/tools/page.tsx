import type { Metadata } from "next";
import Link from "next/link";
import { publicMetadata } from "@/lib/public-metadata";
import { PublicShell } from "@/components/public-shell";
import { developerTools } from "@/lib/acquisition";
import { PublicToolsWorkbench } from "@/components/public-tools-workbench";

export const metadata: Metadata = publicMetadata(
  "Webhook Developer Tools — HMAC Verifier & Backoff Calculator",
  "Free browser-side webhook utilities: verify HMAC-SHA256 signatures, model illustrative retry schedules, validate JSON and generate idempotency keys.",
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
                Verify signatures against raw payloads, calculate illustrative exponential backoff, validate JSON, and generate idempotency keys without leaving the browser.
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
          <p className="mb-5 text-sm text-zinc-400">Inputs are processed in your browser. Use synthetic samples and disposable secrets; never paste production credentials into a web tool.</p>
          <PublicToolsWorkbench />
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{developerTools.map(tool => (
            <article key={tool.slug} className="rounded-2xl border border-zinc-800 bg-[#111114] p-5">
              <h2 className="text-base font-semibold text-zinc-100">{tool.title}</h2>
              <p className="mt-2 text-sm text-zinc-400">{tool.description}</p>
              <Link href={"/tools/" + tool.slug} className="mt-4 inline-flex text-orange-400">Open tool →</Link>
            </article>
          ))}</div>
        </section>
      </main>
    </PublicShell>
  );
}