import Link from "next/link";
import type { ReactNode } from "react";
import { PublicShell } from "@/components/public-shell";
import { comparisonCapabilities, competitorComparisons, type CompetitorComparison } from "@/lib/competitor-comparisons";
import "./competitor-comparison.css";

function ComparisonLayout({ title, intro, children }: { title: string; intro: string; children: ReactNode }) {
  return (
    <PublicShell>
      <main id="main" className="comparison-page mx-auto max-w-6xl space-y-10 px-4 py-14 sm:px-6">
        <div className="space-y-10">
          <header className="max-w-3xl space-y-3">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">WEBHOOK INFRASTRUCTURE</span>
            <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">{title}</h1>
            <p className="text-sm leading-relaxed text-zinc-400">{intro}</p>
          </header>
          {children}
          <div className="flex flex-wrap items-center gap-4 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 text-xs text-zinc-400">
            <Link className="button button-dark" href="/login">Start free →</Link>
            <Link className="text-link" href="/#pricing">View Hookstride pricing</Link>
          </div>
        </div>
      </main>
    </PublicShell>
  );
}

export function CompetitorComparisonPage({ comparison }: { comparison: CompetitorComparison }) {
  return (
    <ComparisonLayout title={comparison.title} intro={comparison.intro}>
      <section aria-labelledby="comparison-capabilities" className="space-y-3 overflow-x-auto rounded-2xl border border-zinc-800/90 bg-[#111113] p-4">
        <h2 id="comparison-capabilities" className="text-base font-semibold text-zinc-100">Compare capabilities</h2>
        <table className="comparison-table min-w-full divide-y divide-zinc-800/80 text-left text-xs" role="table" aria-labelledby="comparison-capabilities">
          <thead role="rowgroup" className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-400">
            <tr role="row">
              <th role="columnheader" scope="col">Capability</th>
              <th role="columnheader" scope="col">Hookstride</th>
              <th role="columnheader" scope="col">{comparison.name}</th>
            </tr>
          </thead>
          <tbody role="rowgroup" className="divide-y divide-zinc-800/60 text-zinc-300">
            {comparisonCapabilities(comparison).map(({ capability, hookstride, competitor }) => (
              <tr key={capability} role="row">
                <th role="rowheader" scope="row">{capability}</th>
                <td role="cell"><span className="comparison-mobile-label" aria-hidden="true">Hookstride</span>{hookstride}</td>
                <td role="cell"><span className="comparison-mobile-label" aria-hidden="true">{comparison.name}</span>{competitor}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </ComparisonLayout>
  );
}

export function CompetitorComparisonIndex({ includeBuildGuide = false }: { includeBuildGuide?: boolean }) {
  return (
    <ComparisonLayout title="Compare webhook infrastructure" intro="See how Hookstride compares for sending, routing and monitoring webhooks.">
      <div className="comparison-index">
        {includeBuildGuide && (
          <article>
            <h2><Link href="/compare/build-vs-buy">Build vs. buy webhook infrastructure</Link></h2>
            <p>Compare operating your own delivery system with using Hookstride.</p>
          </article>
        )}
        {competitorComparisons.map((comparison) => (
          <article key={comparison.slug}>
            <h2><Link href={`/compare/${comparison.slug}`}>{comparison.title}</Link></h2>
            <p>{comparison.description}</p>
          </article>
        ))}
      </div>
    </ComparisonLayout>
  );
}
