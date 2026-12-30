"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { ArrowRight, Search, X, Layers } from "lucide-react";
import { type PublicSource } from "@/lib/public-source-catalog";
import { bundledPublicProviders, providerCategory, providerCategoryLabels, providerDescription } from "@/lib/provider-directory";
import { ProviderLogo } from "@/components/provider-logo";
import { PublicShell } from "@/components/public-redesign-shell";

const PAGE_SIZE = 24;
const featuredOrder = ["stripe", "paystack", "github", "shopify", "resend", "flutterwave", "twilio", "slack", "paypal", "supabase", "vercel", "linear"];

function sortProviders(left: PublicSource, right: PublicSource) {
  const index = (slug: string) => {
    const pos = featuredOrder.indexOf(slug);
    return pos === -1 ? featuredOrder.length : pos;
  };
  return index(left.slug) - index(right.slug) || left.display_name.localeCompare(right.display_name);
}

export function PublicIntegrationDirectory() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [page, setPage] = useState(1);


  const catalog = bundledPublicProviders;
  const categories = useMemo(() => [
    "all",
    ...Object.keys(providerCategoryLabels).filter(cat => catalog.some(row => row.category === cat)),
    ...new Set(catalog.map(row => row.category).filter(cat => cat !== "all" && !Object.hasOwn(providerCategoryLabels, cat))),
  ], [catalog]);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return catalog.filter(source => {
      if (category !== "all" && category !== source.category) return false;
      return !q || [source.display_name, source.slug.replaceAll("_", " "), providerCategory(source.category), providerDescription(source)].some(value => value.toLowerCase().includes(q));
    }).sort(sortProviders);
  }, [catalog, category, query]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const start = (safePage - 1) * PAGE_SIZE;
  const visible = filtered.slice(start, start + PAGE_SIZE);

  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-6xl min-w-0 space-y-7 px-4 py-9 sm:space-y-9 sm:px-6 sm:py-14">
        <section className="flex flex-wrap items-end justify-between gap-4">
          <div className="max-w-2xl space-y-3">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">Integration reference · {catalog.length} providers</span>
            <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">Connect the tools you already use.</h1>
            <p className="text-sm leading-relaxed text-zinc-400">
              Browse provider signature and setup references from payments and commerce to developer tools, messaging and infrastructure. Configure supported incoming connections for Stripe, Paystack, GitHub and others only when available in your project. This is a reference catalog, not a list of connections that are provisionable in every production project.
            </p>
          </div>
          <Link href="/dashboard" className="inline-flex items-center gap-2 rounded-lg border border-zinc-700 bg-[#111113] px-4 py-2.5 text-xs font-medium text-zinc-100 hover:bg-zinc-900">
            <Layers aria-hidden="true" className="h-4 w-4 text-orange-400" /> Manage sources in workspace
          </Link>
        </section>

        <section aria-labelledby="provider-directory" className="min-w-0 space-y-5">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="space-y-1">
              <h2 id="provider-directory" className="text-lg font-semibold text-zinc-100">Explore providers</h2>
              <p className="text-xs text-zinc-400" role="status" aria-live="polite">
                {filtered.length > 0 ? `Showing ${start + 1}–${start + visible.length} of ${filtered.length} providers` : "No matching providers"}
              </p>
            </div>
            <div className="relative w-full sm:max-w-80">
              <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-zinc-500" />
              <input type="search" value={query} onChange={event => { setQuery(event.target.value); setPage(1); }}
                aria-label="Search integrations" placeholder="Search providers…" className="w-full rounded-lg border border-zinc-800 bg-[#09090b] py-2.5 pl-9 pr-9 text-sm text-zinc-100 focus:border-orange-500/70 focus:outline-none" />
              {query && <button type="button" aria-label="Clear search" onClick={() => { setQuery(""); setPage(1); }} className="absolute right-1.5 top-1.5 rounded-md p-2 text-zinc-400 hover:text-zinc-100"><X aria-hidden="true" className="h-4 w-4" /></button>}
            </div>
          </div>
          <div role="group" aria-label="Provider categories" className="flex min-w-0 max-w-full flex-nowrap gap-1.5 overflow-x-auto pb-1 sm:flex-wrap sm:overflow-visible sm:pb-0">
            {categories.map(cat => (
              <button key={cat} type="button" aria-pressed={category === cat} onClick={() => { setCategory(cat); setPage(1); }}
                className={`shrink-0 whitespace-nowrap rounded-lg border px-2.5 py-2 text-xs font-medium cursor-pointer ${category === cat ? "border-orange-500/40 bg-orange-500/20 text-orange-200" : "border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-200"}`}>
                {cat === "all" ? "All providers" : providerCategory(cat)}
              </button>
            ))}
          </div>
          {visible.length > 0 ? (
            <ul className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label="Webhook providers">
              {visible.map(source => (
                <li key={source.slug} className="min-w-0">
                  <Link href={`/integrations/${source.slug}`} prefetch={false} aria-label={`${source.display_name} setup guide`} className="group flex h-full min-w-0 flex-col gap-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-4 transition-colors hover:border-orange-500/50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-orange-500">
                    <div className="flex min-w-0 items-center gap-3">
                      <ProviderLogo slug={source.slug} name={source.display_name} />
                      <div className="min-w-0 flex-1">
                        <h3 className="break-words text-sm font-semibold text-zinc-100">{source.display_name}</h3>
                        <p className="mt-0.5 break-words text-[11px] text-zinc-400">{providerCategory(source.category)}</p>
                      </div>
                      <ArrowRight aria-hidden="true" className="h-4 w-4 shrink-0 text-zinc-500 group-hover:text-orange-400" />
                    </div>
                    <p className="break-words text-xs leading-relaxed text-zinc-400">{providerDescription(source)}</p>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <div className="rounded-xl border border-zinc-800 bg-[#111113] p-6 text-sm text-zinc-400">
              No matching providers. Try another search or category. <button type="button" className="text-orange-400 underline" onClick={() => { setCategory("all"); setQuery(""); setPage(1); }}>Reset filters</button>
            </div>
          )}
          {totalPages > 1 && (
            <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
              <span>Page {safePage} of {totalPages}</span>
              <div className="flex gap-2">
                <button type="button" disabled={safePage <= 1} onClick={() => setPage(safePage - 1)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-4 py-2 text-zinc-200 disabled:opacity-40">Previous</button>
                <button type="button" disabled={safePage >= totalPages} onClick={() => setPage(safePage + 1)} className="rounded-lg border border-zinc-800 bg-[#09090b] px-4 py-2 text-zinc-200 disabled:opacity-40">Next</button>
              </div>
            </div>
          )}
          <p className="text-xs leading-relaxed text-zinc-400">This directory describes provider verification reference metadata. Native connection setup is available only where the exact provider is enabled in your project. Other providers can be verified in your own application before forwarding through the outgoing API. Provider names and marks identify their respective services.</p>
        </section>

        <section id="payload-formats" aria-label="Routing and delivery formats" className="scroll-mt-36 rounded-2xl border border-zinc-800/90 bg-[#111113] p-5">
          <h2 className="text-base font-semibold text-zinc-100">Payload formats and transformations</h2>
          <p className="mt-2 text-sm leading-relaxed text-zinc-400">Choose supported destination formats: standard envelope, original JSON, or a field map. Field maps use JSON fields and fixed values rather than scripts. Outgoing signatures use the destination’s own signing secret and cover delivered bytes, not the original request bytes after formatting. When Shopify is available in your project, register the webhook URL Hookstride gives you in Shopify.</p>
          <div className="mt-4 flex flex-wrap gap-4 text-xs text-orange-400">
            <Link href="/integrations/custom">Custom HMAC guide →</Link>
            <Link href="/docs#provider-credentials">Provider credentials →</Link>
            <Link href="/docs#destination-payload-format">See the supported formats and setup.</Link>
            <Link href="/docs#payload-transformation">Delivery formats →</Link>
          </div>
          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            <div><h3 className="text-sm font-semibold text-zinc-100">Atomic outbound fan-out</h3><p className="mt-1 text-xs text-zinc-400">Use the optional outbound fan-out endpoint where supported; each destination has its own delivery lifecycle.</p><Link className="text-xs text-orange-400 underline" href="/docs/reference#endpoint-post-api-v1-events-fanout">Fan-out API →</Link></div>
            <div><h3 className="text-sm font-semibold text-zinc-100">Destination authentication</h3><p className="mt-1 text-xs text-zinc-400">See the supported request-signing and delivery settings for your destination.</p><Link className="text-xs text-orange-400 underline" href="/docs/reference#endpoint-get-api-v1-destinations-id-delivery">Inspect delivery settings →</Link></div>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}
