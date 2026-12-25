import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import { PublicShell } from "@/components/public-shell";
import { PricingWorkbench } from "@/components/pricing-workbench";

export const metadata: Metadata = publicMetadata(
  "Pricing — Hookstride",
  "Transparent credit-based webhook pricing with Free, prepaid Flex packs, graduated Team capacity, and configurable Custom plans.",
  "/pricing",
);

export default function PricingPage() {
  return (
    <PublicShell>
      <main id="main" className="min-h-screen bg-[#09090b] text-zinc-100">
        <section className="border-b border-zinc-800/80 bg-[#0c0c0f] py-14 sm:py-18">
          <div className="mx-auto max-w-6xl space-y-4 px-6">
            <div className="inline-flex items-center gap-2 rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-orange-300">
              Predictable prepaid billing
            </div>
            <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
              Pricing that scales without surprise overages
            </h1>
            <p className="max-w-2xl text-base leading-relaxed text-zinc-400">
              Start free with 50,000 monthly credits, buy Flex packs that carry
              forward, or scale with marginal Team and Custom capacity.
            </p>
          </div>
        </section>

        <div className="mx-auto max-w-6xl px-6 py-14">
          <PricingWorkbench />
        </div>
      </main>
    </PublicShell>
  );
}
