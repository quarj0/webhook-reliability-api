import Link from "next/link";
import { notFound } from "next/navigation";
import { CheckCircle2, ShieldCheck, ArrowLeft } from "lucide-react";
import { PublicShell } from "@/components/public-redesign-shell";
import { ProviderLogo } from "@/components/provider-logo";
import { fixedIntegrationDetails } from "@/lib/public-integration-details";
import { bundledPublicProviders, canonicalProviderSlug, providerCategory, providerDescription } from "@/lib/provider-directory";
import { publicMetadata } from "@/lib/public-metadata";

// Known providers are resolved from local metadata without a network call.
// Unknown slugs may need a live catalog lookup, so do not switch an SSG route
// to no-store fetching at runtime.
export const dynamic = "force-dynamic";

async function resolveProvider(rawSlug: string) {
  const slug = canonicalProviderSlug(rawSlug);
  if (!/^[a-z0-9][a-z0-9_-]{0,79}$/.test(slug)) return null;
  const fixed = Object.hasOwn(fixedIntegrationDetails, slug) ? fixedIntegrationDetails[slug as keyof typeof fixedIntegrationDetails] : null;
  const source = bundledPublicProviders.find(row => row.slug === slug);
  if (!source && !fixed) return null;

  const name = source?.display_name ?? fixed![0];
  const category = source ? providerCategory(source.category) : fixed![1];
  const header = fixed?.[2] ?? (source?.signature_header || "See provider documentation");
  const algorithm = source?.verified === false ? "Native verification unavailable" : fixed?.[3] ?? (source?.scheme.replaceAll("_", " ") || "See provider documentation");
  return {
    slug, name, category, header, algorithm,
    verified: source?.verified,
    setupReference: ["stripe", "paystack", "github", "shopify", "custom", "checkout", "sumsub", "standard_webhooks"].includes(slug),
    replayWindow: "See project settings",
    summary: providerDescription({ slug, display_name: name }),
    sampleEvents: fixed?.[4] as readonly string[] ?? [],
  };
}

type Props = { params: Promise<{ slug: string }> };

export async function generateMetadata({ params }: Props) {
  const { slug } = await params;
  const provider = await resolveProvider(slug);
  if (!provider) notFound();
  return publicMetadata(provider.name + " Webhook Reference", provider.summary, "/integrations/" + provider.slug);
}

export default async function IntegrationDetailPage({ params }: Props) {
  const provider = await resolveProvider((await params).slug);
  if (!provider) notFound();
  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-5xl min-w-0 space-y-8 px-4 py-12 sm:px-6">
        <Link href="/integrations" className="inline-flex items-center gap-2 text-xs text-orange-400 hover:underline"><ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" /> All integrations</Link>

        <section className="space-y-4">
          <div className="flex min-w-0 items-start gap-4">
            <ProviderLogo slug={provider.slug} name={provider.name} size="large" />
            <div className="min-w-0 flex-1 space-y-1">
              <p className="font-mono text-[11px] uppercase tracking-wider text-orange-400">{provider.category}</p>
              <h1 className="break-words text-2xl font-bold tracking-tight text-zinc-50 sm:text-3xl">{provider.name} Webhook Reference</h1>
              <p className="text-sm leading-relaxed text-zinc-400">{provider.summary}</p>
            </div>
          </div>
          <p className="max-w-2xl text-sm leading-relaxed text-zinc-400">Provider verification reference, not a promise of production provisioning. Your project determines which connections and credentials are available.</p>
          <Link href="/dashboard" className="inline-flex rounded-lg border border-zinc-700 bg-[#111113] px-4 py-2 text-xs font-medium text-zinc-100 hover:border-orange-500/50">Manage incoming sources →</Link>
        </section>

        <section aria-label="Provider signing requirements" className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="min-w-0 rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Signature Header</div>
            <div className="mt-1 break-words font-mono text-xs text-orange-300">{provider.header}</div>
          </div>
          <div className="min-w-0 rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Verification</div>
            <div className="mt-1 break-words font-mono text-xs text-zinc-100">{provider.algorithm}</div>
          </div>
          <div className="min-w-0 rounded-xl border border-zinc-800 bg-[#111113] p-4">
            <div className="font-mono text-[10px] uppercase text-zinc-500">Replay Policy</div>
            <div className="mt-1 font-mono text-xs text-emerald-300">{provider.replayWindow}</div>
          </div>
        </section>

        <section className="space-y-3 rounded-xl border border-zinc-800 bg-[#111113] p-5">
          <h2 className="text-base font-semibold text-zinc-100">Set up an incoming source</h2>
          {!provider.setupReference || provider.verified === false ? (
            <p className="text-sm leading-relaxed text-zinc-400">This page is reference metadata; a native connection is not confirmed here. Verify the sender’s webhook in your application using its official documentation before forwarding through the outgoing API. Configure native setup only if this provider is actually available in your project.</p>
          ) : (
            <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed text-zinc-400">
              <li>Select a project and an available provider in Incoming sources.</li>
              <li>Use the generated incoming endpoint in the provider’s webhook settings. Configure the signing credential specified in the provider’s official documentation.</li>
              <li>Choose matching routes and destinations; test with a provider-generated notification and inspect the resulting delivery evidence.</li>
            </ol>
          )}
          {provider.slug === "paystack" && <p className="text-sm leading-relaxed text-zinc-400">Prefer the endpoint’s <code>whsec_</code> signing secret for timestamped webhook verification. The legacy X-Paystack-Signature uses HMAC-SHA512 and requires a full-access <code>sk_</code> API key; assess the credential risk before using that compatibility mode.</p>}
          <Link className="inline-flex text-xs text-orange-400" href="/docs#provider-credentials">Provider credential guidance →</Link>
        </section>

        <section className="overflow-hidden rounded-2xl border border-zinc-800 bg-[#111113]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 bg-[#0c0c0e] px-4 py-2.5 font-mono text-xs text-zinc-300">
            <span>Receiver verification reference</span>
            <span className="inline-flex items-center gap-1.5 text-emerald-400"><ShieldCheck aria-hidden="true" className="h-3.5 w-3.5" /> Provider guidance</span>
          </div>
          <pre className="whitespace-pre-wrap break-words p-4 font-mono text-xs text-emerald-300" tabIndex={0} aria-label="Code example">
            <code>Verify the original sender signature using the provider’s documented scheme and required credential. Outgoing signatures cover the bytes delivered to the destination.</code>
          </pre>
          <Link className="block px-4 pb-4 text-xs text-orange-400" href="/docs#payload-transformation">Routing and payload formats →</Link>
        </section>

        {provider.sampleEvents.length > 0 && <section className="space-y-3 rounded-xl border border-zinc-800 bg-[#111113] p-5">
          <h2 className="text-sm font-semibold text-zinc-100">Common Event Topics</h2>
          <div className="flex flex-wrap gap-2">
            {provider.sampleEvents.map(ev => (
              <span key={ev} className="inline-flex max-w-full items-center gap-1.5 break-all rounded-md border border-zinc-800 bg-[#09090b] px-2.5 py-1 font-mono text-xs text-zinc-300">
                <CheckCircle2 aria-hidden="true" className="h-3 w-3 shrink-0 text-orange-400" /> {ev}
              </span>
            ))}
          </div>
        </section>}
      </main>
    </PublicShell>
  );
}
