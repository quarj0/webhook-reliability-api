import type { ReactNode } from "react";
import Link from "next/link";
import { PublicShell } from "@/components/public-redesign-shell";
import { CopyIconButton } from "@/components/copy-icon-button";

export function PublicClientGuide({title, description, children}: {title:string;description:string;children:ReactNode}) {
  return <PublicShell><main id="main" className="mx-auto w-full max-w-5xl min-w-0 space-y-8 px-4 py-12 sm:px-6">
    <Link href="/docs" className="text-sm text-orange-400 underline">← Developer documentation</Link>
    <header className="space-y-3"><span className="font-mono text-xs uppercase text-orange-400">Developer tools</span><h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">{title}</h1><p className="text-sm leading-relaxed text-zinc-400">{description}</p></header>
    {children}
  </main></PublicShell>;
}
export function GuideSection({id,title,children}:{id:string;title:string;children:ReactNode}) {
  return <section id={id} className="scroll-mt-24 space-y-4 rounded-xl border border-zinc-800 bg-[#111113] p-4 sm:p-6"><h2 className="text-xl font-semibold text-zinc-100">{title}</h2><div className="space-y-3 text-sm leading-relaxed text-zinc-400">{children}</div></section>;
}
export function GuideCode({id,code,label}:{id:string;code:string;label:string}) {
  return <div className="relative overflow-hidden rounded-lg border border-zinc-800 bg-[#09090b]"><CopyIconButton value={code} label={label} className="absolute right-2 top-2" /><pre tabIndex={0} className="overflow-x-auto whitespace-pre p-4 pr-12 font-mono text-xs text-zinc-100"><code id={id}>{code}</code></pre></div>;
}
