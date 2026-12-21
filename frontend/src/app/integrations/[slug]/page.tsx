import Link from "next/link";
import { notFound } from "next/navigation";
import { CheckCircle2, ShieldCheck } from "lucide-react";
import { PublicShell } from "@/components/public-shell";
import { fetchPublicSourceCatalog } from "@/lib/backend";
import { parsePublicSourceCatalog } from "@/lib/public-source-catalog";
import { publicMetadata } from "@/lib/public-metadata";

const fallback = {
  stripe: ["Stripe", "Payments", "Stripe-Signature", "Timestamped HMAC-SHA256", ["payment_intent.succeeded", "invoice.paid"]],
  paystack: ["Paystack", "Payments", "Provider signing header", "Endpoint signing secret; legacy HMAC-SHA512", ["charge.success"]],
  github: ["GitHub", "Developer Tools", "X-Hub-Signature-256", "HMAC-SHA256", ["push", "pull_request"]],
  shopify: ["Shopify", "Commerce", "X-Shopify-Hmac-Sha256", "Base64 HMAC-SHA256", ["orders/paid"]],
  resend: ["Resend", "Messaging & Email", "Svix-Signature", "Standard Webhooks", ["email.delivered", "email.bounced"]],
  custom: ["Custom HMAC", "Platform & custom", "X-Webhook-Signature", "Timestamped HMAC-SHA256", []],
} as const;
export function generateStaticParams() { return [...Object.keys(fallback), "custom-hmac"].map(slug => ({ slug })); }

async function resolveProvider(slug: string) {
  if (slug === "custom-hmac") slug = "custom";
  if (!/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug)) return null;
  const fixed = Object.hasOwn(fallback, slug) ? fallback[slug as keyof typeof fallback] : null;
  if (fixed) return {
    name: fixed[0], category: fixed[1], header: fixed[2], algorithm: fixed[3],
    replayWindow: "See project settings",
    summary: "Verify and route supported notifications. Check your project for provider availability.",
    sampleEvents: fixed[4] as readonly string[],
  };
  try {
    const response = await fetchPublicSourceCatalog();
    if (response.status !== 200 || response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") return null;
    const source = parsePublicSourceCatalog(await response.json())?.find(row => row.slug === slug);
    if (!source) return null;
    return {
      name: source.display_name, category: source.category.replaceAll("_", " "),
      header: source.signature_header || "See provider documentation",
      algorithm: source.verified === false ? "Native verification unavailable" : source.scheme.replaceAll("_", " "),
      replayWindow: "See project settings",
      summary: "Catalog metadata. Check your project for provider availability.",
      sampleEvents: [] as readonly string[],
    };
  } catch { return null; }
}

type Props = { params: Promise<{ slug: string }> };
export async function generateMetadata({ params }: Props) {
  const { slug } = await params;
  const provider = await resolveProvider(slug);
  if (!provider) notFound();
  return publicMetadata(provider.name + " Webhook Integration", provider.summary, "/integrations/" + slug);
}
export default async function IntegrationDetailPage({ params }: Props) {
  const provider = await resolveProvider((await params).slug);
  if (!provider) notFound();
  return (
    <PublicShell>

      <main id="main" className="mx-auto max-w-5xl space-y-8 px-4 py-12 sm:px-6">
        <section className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] text-emerald-300">
              Catalog entry
            </span>
            <span className="font-mono text-xs text-zinc-400">{provider.category}</span>
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50">
            {provider.name} Webhook Integration
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-zinc-400">
            {provider.summary}
          </p>
        </section>

        <section className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Signature Header</div>
            <div className="mt-1 font-mono text-xs text-orange-300">{provider.header}</div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Verification</div>
            <div className="mt-1 font-mono text-xs text-zinc-100">{provider.algorithm}</div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Replay Policy</div>
            <div className="mt-1 font-mono text-xs text-emerald-300">{provider.replayWindow}</div>
          </div>
        </section>

        <section className="overflow-hidden rounded-2xl border border-zinc-800 bg-[#111113]">
          <div className="flex items-center justify-between border-b border-zinc-800 bg-[#0c0c0e] px-4 py-2.5 font-mono text-xs text-zinc-300">
            <span>Receiver verification reference</span>
            <span className="inline-flex items-center gap-1.5 text-emerald-400">
              <ShieldCheck className="h-3.5 w-3.5" />
              Provider guidance
            </span>
          </div>
          <pre className="overflow-x-auto p-4 font-mono text-xs text-emerald-300">
            <code>Verify the original sender signature using the provider’s documented scheme and required credential. Availability depends on the project.</code>
          </pre>
          <Link className="block px-4 pb-4 text-xs text-orange-400" href="/docs#provider-credentials">Provider credential guidance →</Link>
        </section>

        {provider.sampleEvents.length > 0 && <section className="rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3">
          <h2 className="text-sm font-semibold text-zinc-100">Common Event Topics</h2>
          <div className="flex flex-wrap gap-2">
            {provider.sampleEvents.map((ev) => (
              <span
                key={ev}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 font-mono text-xs text-zinc-300"
              >
                <CheckCircle2 className="h-3 w-3 text-orange-400" />
                {ev}
              </span>
            ))}
          </div>
        </section>}
      </main>
    </PublicShell>
  );
}
