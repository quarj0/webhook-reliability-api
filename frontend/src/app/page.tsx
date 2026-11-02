import Link from "next/link";
import { ArrowRight, CheckCircle2, Clock3, ShieldCheck } from "lucide-react";

export default function HomePage() {
  return (
    <div>
      <header className="wrap flex items-center justify-between py-7">
        <Link className="brand" href="/">HOOKSTRIDE<span>.</span></Link>
        <nav className="flex flex-wrap items-center gap-4"><Link className="text-sm" href="/how-it-works">How it works</Link><Link className="text-sm" href="/docs">Docs</Link><Link className="btn secondary" href="/login">Developer console <ArrowRight size={15}/></Link></nav>
      </header>
      <main>
        <section className="wrap max-w-4xl py-24 md:py-32">
          <p className="mb-7 text-sm font-semibold uppercase tracking-[.22em] text-emerald-300">Reliable event infrastructure</p>
          <h1 className="max-w-4xl text-5xl font-extrabold leading-[1.08] tracking-tight md:text-7xl">Webhooks that keep working when systems don&apos;t.</h1>
          <p className="muted mt-8 max-w-2xl text-lg leading-8">Send signed events, retry transient failures, and inspect every delivery. Your application owns its business logic. Hookstride handles dependable delivery.</p>
          <div className="mt-10 flex flex-wrap gap-4">
            <Link className="btn" href="/login">Open developer console <ArrowRight size={16}/></Link>
            <a className="btn secondary" href="#features">Explore the features</a>
          </div>
        </section>
        <section id="features" className="wrap grid-cards pb-24">
          {[{title:"Durable delivery",description:"Persist events before they are queued, and reconcile failed delivery attempts.",icon:CheckCircle2},
            {title:"Retries and replay",description:"Recover from temporary failures with backoff and manual replay.",icon:Clock3},
            {title:"Signed webhooks",description:"Verify destinations with HMAC signatures and project-scoped credentials.",icon:ShieldCheck}
          ].map(({title,description,icon:Icon})=><article key={title} className="panel p-7"><Icon size={25} className="text-emerald-300"/><h2 className="mt-6 text-xl font-bold">{title}</h2><p className="muted mt-3 leading-7">{description}</p></article>)}
        </section>
      </main>
      <footer className="wrap border-t border-slate-700 py-8 text-sm muted">Hookstride — dependable systems, clear delivery history. · <Link href="/support">Support</Link> · <Link href="/docs">Docs</Link> · <Link href="/terms">Terms</Link> · <Link href="/privacy">Privacy</Link></footer>
    </div>
  );
}
