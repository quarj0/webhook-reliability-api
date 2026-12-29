import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import {PublicShell} from "@/components/public-shell";

type Topic = { title: string; path: string; sections: ReadonlyArray<readonly [string, string]> };

export function DocsClientPage({ topic, title, description, children }: {
  topic: Topic;
  title: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <PublicShell>
      <main id="main" className="mx-auto w-full max-w-5xl min-w-0 space-y-12 px-4 py-12 sm:px-6 docs-client-guide">
        <section id="overview" className="space-y-4 scroll-mt-24">
          <Link href="/docs" className="inline-flex items-center gap-1.5 font-mono text-xs text-zinc-400 hover:text-zinc-100">
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" /> Developer guides
          </Link>
          <span className="block font-mono text-[11px] uppercase tracking-wider text-orange-400">Developer tools</span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-100 sm:text-4xl">{title}</h1>
          <p className="max-w-2xl text-sm leading-relaxed text-zinc-400">{description}</p>
        </section>
        <nav aria-label={topic.title+" sections"} className="flex flex-wrap gap-2 text-xs text-zinc-400">{topic.sections.map(([id,label])=><a className="rounded-md border border-zinc-800 px-2 py-1 hover:text-zinc-100" key={id} href={"#"+id}>{label}</a>)}</nav>
        {children}
      </main>
    </PublicShell>
  );
}

export function ClientGuideSection({ id, title, children }: {
  id: string; title: string; children: React.ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-heading`} className="space-y-4 scroll-mt-24">
      <h2 id={`${id}-heading`} className="text-2xl font-semibold tracking-tight text-zinc-100">{title}</h2>
      <div className="space-y-3 text-sm leading-relaxed text-zinc-400">{children}</div>
    </section>
  );
}
