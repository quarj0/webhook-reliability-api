import type { ReactNode } from "react";
import { PublicShell } from "@/components/public-shell";

export function LegalShell({ title, children }: { title: string; children: ReactNode }) {
  return <PublicShell><main id="main">
    <section className="page-hero"><div className="container narrow">
      <span className="eyebrow">LEGAL · HOOKSTRIDE</span>
      <h1>{title}</h1>
      <p>Clear information about your use of Hookstride and the responsibilities of every workspace.</p>
      <span className="updated">Effective 31 October 2026</span>
    </div></section>
    <article className="container narrow page-copy py-16">{children}</article>
  </main></PublicShell>;
}

export function LegalSection({ title, children }: { title: string; children: ReactNode }) {
  return <section>
    <h2>{title}</h2>
    <div>{children}</div>
  </section>;
}
