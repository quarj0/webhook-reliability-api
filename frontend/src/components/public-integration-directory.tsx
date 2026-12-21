"use client";

import { useEffect, useMemo, useState } from "react";
import { parsePublicSourceCatalog } from "@/lib/public-source-catalog";
import Link from "next/link";
import {
  Search,
  Check,
  Code2,
  Copy,
  ShieldCheck,
  Webhook,
  Layers,
} from "lucide-react";

import { PublicShell } from "@/components/public-shell";

type AuthScheme = "HMAC-SHA256" | "HMAC-SHA512" | "Base64-HMAC" | "Timestamped-HMAC" | "Bearer/Token";

interface CatalogSource {
  id: string;
  name: string;
  slug: string;
  category: "Payments" | "Commerce" | "Developer Tools" | "Messaging & Email" | "Billing & ERP" | "Identity & Ops";
  header: string;
  algorithm: AuthScheme | string;
  metadataOnly?: boolean;
  featured?: boolean;
  summary: string;
  sampleEvents: string[];
}

const FEATURED_SOURCES: CatalogSource[] = [
  {
    id: "stripe",
    name: "Stripe",
    slug: "stripe",
    category: "Payments",
    header: "Stripe-Signature",
    algorithm: "Timestamped-HMAC",
    featured: true,
    summary: "Timestamped raw-body signature verification and eligible routing.",
    sampleEvents: ["payment_intent.succeeded", "invoice.paid", "charge.refunded"],
  },
  {
    id: "paystack",
    name: "Paystack",
    slug: "paystack",
    category: "Payments",
    header: "Provider signing header",
    algorithm: "Timestamped-HMAC",
    featured: true,
    summary: "Prefer the endpoint’s whsec_ signing secret for timestamped webhook verification. Legacy X-Paystack-Signature uses HMAC-SHA512 and requires a full-access sk_ API key.",
    sampleEvents: ["charge.success", "transfer.success", "refund.processed"],
  },
  {
    id: "github",
    name: "GitHub",
    slug: "github",
    category: "Developer Tools",
    header: "X-Hub-Signature-256",
    algorithm: "HMAC-SHA256",
    featured: true,
    summary: "Webhook-secret verification for repository, CI, and release events.",
    sampleEvents: ["push", "pull_request.opened", "workflow_run.completed"],
  },
  {
    id: "shopify",
    name: "Shopify",
    slug: "shopify",
    category: "Commerce",
    header: "X-Shopify-Hmac-Sha256",
    algorithm: "Base64-HMAC",
    featured: true,
    summary: "Base64 HMAC digest validation where Shopify setup is enabled.",
    sampleEvents: ["orders/paid", "fulfillments/create", "refunds/create"],
  },
  {
    id: "resend",
    name: "Resend",
    slug: "resend",
    category: "Messaging & Email",
    header: "Svix-Signature",
    algorithm: "Standard Webhooks",
    summary: "Catalog metadata for delivery, bounce, and complaint notifications.",
    sampleEvents: ["email.delivered", "email.bounced", "email.complained"],
  },
  {
    id: "custom-hmac",
    name: "Custom HMAC Sender",
    slug: "custom-hmac",
    category: "Identity & Ops",
    header: "X-Webhook-Signature",
    algorithm: "HMAC-SHA256",
    featured: true,
    summary: "Bring internal microservices or partner webhooks with project-scoped secret rotation.",
    sampleEvents: ["order.created", "device.alert", "verification.completed"],
  },
];

// The backend catalog is public metadata only. It never establishes runtime
// availability or entitlement. Curated examples remain available during outage.
const CATEGORY_NAMES: Record<string, CatalogSource["category"]> = {
  payments: "Payments", commerce: "Commerce", developer: "Developer Tools",
  messaging: "Messaging & Email", identity: "Identity & Ops", productivity: "Billing & ERP",
  platform: "Identity & Ops", custom: "Identity & Ops",
};
const SCHEME_NAMES: Record<string, string> = {
  hmac_sha256: "HMAC-SHA256", hmac_sha512: "HMAC-SHA512", hmac_sha1: "HMAC-SHA1",
  shared_secret: "Shared secret", standard_webhooks: "Standard Webhooks",
};

const CATEGORIES = [
  "All",
  "Payments",
  "Commerce",
  "Developer Tools",
  "Messaging & Email",
  "Billing & ERP",
  "Identity & Ops",
] as const;

const PAGE_SIZE = 15;

export function PublicIntegrationDirectory({paystackGuidance}: {paystackGuidance: string}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<(typeof CATEGORIES)[number]>("All");
  const [authFilter, setAuthFilter] = useState<string>("All");
  const [page, setPage] = useState(1);
  const [guidance, setGuidance] = useState("stripe");
  const [copied, setCopied] = useState(false);
  const featuredSources = useMemo(() => FEATURED_SOURCES.map(row => row.id === "paystack" ? {...row, summary: paystackGuidance} : row), [paystackGuidance]);
  const examples = featuredSources.filter(row => ["stripe", "paystack", "github", "shopify"].includes(row.id));
  const example = examples.find(row => row.id === guidance) ?? examples[0];
  const [directory, setDirectory] = useState<CatalogSource[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const response = await fetch("/api/public-source-catalog", { cache: "no-store", signal: controller.signal });
        if (!response.ok || response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") return;
        const catalog = parsePublicSourceCatalog(await response.json());
        if (!catalog || controller.signal.aborted) return;
        setDirectory(catalog.map(source => ({
          id: source.slug, name: source.display_name, slug: source.slug,
          category: CATEGORY_NAMES[source.category] ?? "Identity & Ops",
          header: source.signature_header || "See provider documentation",
          algorithm: source.verified === false ? "Native verification unavailable" : SCHEME_NAMES[source.scheme] ?? source.scheme.replace(/_/g, " "),
          metadataOnly: true,
          summary: "Catalog entry — check availability in your workspace.",
          sampleEvents: [],
        })));
      } catch {
        // Keep curated, clearly labeled examples; never invent catalog rows.
      }
    })();
    return () => controller.abort();
  }, []);
  const fullCatalog = directory ?? featuredSources;
  const availableSchemes = useMemo(() => [...new Set(fullCatalog.map(row => row.algorithm))].sort(), [fullCatalog]);

  const filteredDirectory = useMemo(() => {
    const q = query.trim().toLowerCase();
    return fullCatalog.filter((item) => {
      if (category !== "All" && item.category !== category) return false;
      if (authFilter !== "All" && item.algorithm !== authFilter) return false;
      if (!q) return true;
      return (
        item.name.toLowerCase().includes(q) ||
        item.header.toLowerCase().includes(q) ||
        item.category.toLowerCase().includes(q) ||
        item.algorithm.toLowerCase().includes(q)
      );
    });
  }, [query, category, authFilter, fullCatalog]);

  const totalPages = Math.max(1, Math.ceil(filteredDirectory.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedRows = useMemo(
    () => filteredDirectory.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filteredDirectory, safePage]
  );

  return (
    <PublicShell>

      <main id="main" className="mx-auto max-w-6xl space-y-12 px-4 py-14 sm:px-6">
        <section className="flex flex-wrap items-end justify-between gap-4">
          <div className="max-w-2xl space-y-3">
            <span className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-wider text-emerald-400">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              {directory ? `${directory.length} catalog entries · availability varies` : "Source catalog · availability varies"}
            </span>
            <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
              Webhook sources and signature verification.
            </h1>
            <p className="text-sm leading-relaxed text-zinc-400">
              Explore incoming connections for Stripe, Paystack, GitHub and other providers. Search the catalog by category or verification scheme, and check project availability in Connections.
            </p>
          </div>
          <Link
            href="/dashboard?section=sources"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-[#111113] px-4 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-900"
          >
            <Layers className="h-3.5 w-3.5 text-orange-400" /> Provision in workspace
          </Link>
        </section>

        {/* Featured Anchor Cards (6 max) */}
        <section className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {featuredSources.map((src) => (
            <div key={src.id} className="rounded-xl border border-zinc-800/90 bg-[#111113] p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Webhook className="h-4 w-4 text-orange-400" />
                  <h2 className="text-sm font-semibold text-zinc-100">{src.name}</h2>
                </div>
                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                  Catalog example
                </span>
              </div>
              <p className="text-xs text-zinc-400 leading-relaxed">{src.summary}</p>
              <div className="flex items-center justify-between pt-1 font-mono text-[10px] text-zinc-500">
                <span>{src.header}</span>
                <span>{src.algorithm}</span>
              </div>
            </div>
          ))}
        </section>

        {/* Searchable Full Directory (100+ Sources) */}
        <section className="space-y-4 rounded-2xl border border-zinc-800/90 bg-[#111113] p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-zinc-100">{directory ? "Source catalog" : "Provider examples"}</h2>
              <p className="text-xs text-zinc-400">
                Showing {pagedRows.length} of {filteredDirectory.length} matching {directory ? "catalog entries" : "provider examples"}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-zinc-500" />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setPage(1);
                  }}
                  aria-label="Search provider examples"
                  placeholder="Search providers..."
                  className="w-60 rounded-lg border border-zinc-800 bg-[#09090b] py-1.5 pl-8 pr-3 font-mono text-xs text-zinc-100 focus:border-orange-500/70 focus:outline-none"
                />
              </div>
              <select
                aria-label="Filter signature scheme"
                value={authFilter}
                onChange={(e) => {
                  setAuthFilter(e.target.value);
                  setPage(1);
                }}
                className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-200"
              >
                <option value="All">All auth schemes</option>
                {availableSchemes.map(scheme => <option key={scheme} value={scheme}>{scheme}</option>)}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {CATEGORIES.map((cat) => (
              <button
                key={cat}
                type="button"
                aria-pressed={category === cat}
                onClick={() => {
                  setCategory(cat);
                  setPage(1);
                }}
                className={`rounded-md border px-2.5 py-1 font-mono text-[11px] cursor-pointer ${
                  category === cat
                    ? "border-orange-500/40 bg-orange-500/20 text-orange-200"
                    : "border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>

          <div className="overflow-x-auto rounded-xl border border-zinc-800/80">
            <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
              <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-4 py-2.5">Source</th>
                  <th className="px-4 py-2.5">Category</th>
                  <th className="px-4 py-2.5">Signature Header</th>
                  <th className="px-4 py-2.5">Scheme</th>
                  <th className="px-4 py-2.5 text-right">Route</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60">
                {pagedRows.length === 0 && <tr><td colSpan={5} className="px-4 py-4 text-zinc-400">No matching providers. Try another search or filter.</td></tr>}
                {pagedRows.map((row) => (
                  <tr key={row.id} className="hover:bg-zinc-900/50">
                    <td className="px-4 py-2.5 font-medium text-zinc-100">{row.name}</td>
                    <td className="px-4 py-2.5 text-zinc-400">{row.category}</td>
                    <td className="px-4 py-2.5 font-mono text-orange-300">{row.header}</td>
                    <td className="px-4 py-2.5 font-mono text-zinc-400">{row.algorithm}</td>
                    <td className="px-4 py-2.5 text-right">
                      <Link
                        href={`/integrations/${row.slug}`}
                        className="font-mono text-orange-400 hover:text-orange-300"
                      >
                        Docs →
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between pt-1 text-xs text-zinc-400">
            <span className="font-mono">
              Page {safePage} of {totalPages}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded-md border border-zinc-800 bg-[#09090b] px-3 py-1 font-mono text-zinc-200 disabled:opacity-40 cursor-pointer"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="rounded-md border border-zinc-800 bg-[#09090b] px-3 py-1 font-mono text-zinc-200 disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </section>

        <section id="payload-formats" aria-label="Routing and delivery formats" className="scroll-mt-36 overflow-hidden rounded-2xl border border-zinc-800/90 bg-[#111113]">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/90 bg-[#0c0c0e] px-4 py-3">
            <div className="flex flex-wrap items-center gap-1.5" aria-label="Provider verification reference">
              <Code2 className="mr-1 h-4 w-4 text-orange-400" />
              {examples.map(row => <button key={row.id} type="button" aria-pressed={row.id === guidance}
                onClick={() => { setGuidance(row.id); setCopied(false); }}
                className={`rounded-md px-2.5 py-1 font-mono text-[11px] ${row.id === guidance ? "border border-orange-500/30 bg-orange-500/20 text-orange-200" : "text-zinc-400 hover:text-zinc-100"}`}>{row.id}</button>)}
            </div>
            <button type="button" onClick={() => { void navigator.clipboard.writeText(example.summary).then(() => setCopied(true)).catch(() => setCopied(false)); }}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 font-mono text-[11px] text-zinc-300">
              {copied ? <><Check className="h-3 w-3" /> Copied</> : <><Copy className="h-3 w-3" /> Copy</>}
            </button>
          </div>
          <pre className="overflow-x-auto whitespace-pre-wrap p-4 font-mono text-xs text-emerald-300"><code>{example.summary}</code></pre>
          <div className="flex items-center gap-2 border-t border-zinc-800/90 bg-[#0c0c0e] px-4 py-2.5 text-xs text-zinc-400">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            <span>The outgoing signature covers the delivered bytes, not the original request bytes after formatting. <Link href="/docs#provider-credentials">Provider credential guidance →</Link> · <Link href="/docs#payload-transformation">Delivery formats →</Link> · <Link href="https://status.hookstride.com/">Service status →</Link></span>
          </div>
        </section>
      </main>
    </PublicShell>
  );
}