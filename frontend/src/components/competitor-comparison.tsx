import Link from "next/link";
import type { ReactNode } from "react";
import { PublicShell } from "@/components/public-shell";
import { comparisonCapabilities, competitorComparisons, type CompetitorComparison } from "@/lib/competitor-comparisons";
import "./competitor-comparison.css";

function ComparisonLayout({ title, intro, children }: { title: string; intro: string; children: ReactNode }) {
  return (
    <PublicShell>
      <main id="main" className="comparison-page">
        <div className="container comparison-inner">
          <header className="comparison-intro">
            <span className="eyebrow">WEBHOOK INFRASTRUCTURE</span>
            <h1>{title}</h1>
            <p>{intro}</p>
          </header>
          {children}
          <div className="comparison-actions">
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
      <section aria-labelledby="comparison-capabilities">
        <h2 id="comparison-capabilities">Compare capabilities</h2>
        <table className="comparison-table" role="table" aria-labelledby="comparison-capabilities">
          <thead role="rowgroup">
            <tr role="row">
              <th role="columnheader" scope="col">Capability</th>
              <th role="columnheader" scope="col">Hookstride</th>
              <th role="columnheader" scope="col">{comparison.name}</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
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
