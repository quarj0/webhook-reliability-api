import type { ReactNode } from "react";
import Link from "next/link";

export function LegalShell({ title, children }: { title: string; children: ReactNode }) {
  return <div className="min-h-screen"><header className="wrap flex items-center justify-between py-7">
    <Link className="brand" href="/">HOOKSTRIDE<span>.</span></Link>
    <Link href="/support" className="btn secondary">Support</Link>
  </header><main className="wrap max-w-4xl pb-24 pt-12">
    <p className="text-sm uppercase tracking-widest text-emerald-300">Legal</p>
    <h1 className="mt-5 text-4xl font-bold">{title}</h1>
    <p className="muted mt-3 text-sm">Effective 31 October 2026</p>
    <article className="mt-9 space-y-6 leading-8">{children}</article>
  </main></div>;
}

export function LegalSection({ title, children }: { title: string; children: ReactNode }) {
  return <section className="panel p-6">
    <h2 className="mb-3 text-xl font-semibold">{title}</h2>
    <div className="muted leading-8">{children}</div>
  </section>;
}
