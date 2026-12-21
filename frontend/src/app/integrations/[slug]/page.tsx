import React from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ArrowRight, CheckCircle2, ShieldCheck } from "lucide-react";

import { PublicShell } from "@/components/public-shell";

interface ProviderDetail {
  slug: string;
  name: string;
  category: string;
  header: string;
  algorithm: string;
  replayWindow: string;
  summary: string;
  sampleEvents: string[];
  verifierCode: string;
}

const ANCHOR_PROVIDERS: Record<string, ProviderDetail> = {
  stripe: {
    slug: "stripe",
    name: "Stripe",
    category: "Payments",
    header: "Stripe-Signature",
    algorithm: "Timestamped HMAC-SHA256",
    replayWindow: "300s recommended tolerance",
    summary:
      "Ingests raw Stripe webhook bodies, validates timestamped signatures, deduplicates retries, and routes matching events to one or more destinations.",
    sampleEvents: ["payment_intent.succeeded", "invoice.paid", "charge.refunded"],
    verifierCode: `import crypto from "crypto";

export function verifyHookstrideSignature(rawBody: string, header: string, secret: string) {
  const [tPart, v1Part] = header.split(",");
  const ts = tPart?.replace("t=", "");
  const expected = crypto
    .createHmac("sha256", secret)
    .update(\`\${ts}.\${rawBody}\`)
    .digest("hex");

  return crypto.timingSafeEqual(
    Buffer.from(v1Part?.replace("v1=", "") ?? "", "hex"),
    Buffer.from(expected, "hex")
  );
}`,
  },
  paystack: {
    slug: "paystack",
    name: "Paystack",
    category: "Payments",
    header: "x-paystack-signature",
    algorithm: "HMAC-SHA512",
    replayWindow: "Idempotency-Key + receipt deduplication",
    summary:
      "Verifies Paystack SHA-512 webhook digests over exact raw bytes before fan-out to ledger, fulfillment, or notification receivers.",
    sampleEvents: ["charge.success", "transfer.success", "refund.processed"],
    verifierCode: `import crypto from "crypto";

export function verifyPaystackRaw(rawBody: string, sigHeader: string, secretKey: string) {
  const expected = crypto
    .createHmac("sha512", secretKey)
    .update(rawBody)
    .digest("hex");

  return crypto.timingSafeEqual(
    Buffer.from(sigHeader, "utf8"),
    Buffer.from(expected, "utf8")
  );
}`,
  },
  github: {
    slug: "github",
    name: "GitHub",
    category: "Developer Tools",
    header: "X-Hub-Signature-256",
    algorithm: "HMAC-SHA256 (sha256= prefixed)",
    replayWindow: "Delivery GUID deduplication",
    summary:
      "Authenticates GitHub repository, workflow, and release webhooks with constant-time signature verification and topic filtering.",
    sampleEvents: ["push", "pull_request.opened", "workflow_run.completed"],
    verifierCode: `import crypto from "crypto";

export function verifyGitHub(rawBody: string, sigHeader: string, secret: string) {
  const expected =
    "sha256=" +
    crypto.createHmac("sha256", secret).update(rawBody).digest("hex");

  return crypto.timingSafeEqual(
    Buffer.from(sigHeader, "utf8"),
    Buffer.from(expected, "utf8")
  );
}`,
  },
  shopify: {
    slug: "shopify",
    name: "Shopify",
    category: "Commerce",
    header: "X-Shopify-Hmac-Sha256",
    algorithm: "Base64 HMAC-SHA256",
    replayWindow: "Topic + webhook ID deduplication",
    summary:
      "Validates Base64-encoded Shopify HMAC digests on raw UTF-8 payloads before routing orders, inventory updates, and refunds.",
    sampleEvents: ["orders/paid", "fulfillments/create", "refunds/create"],
    verifierCode: `import crypto from "crypto";

export function verifyShopify(rawBody: string, hmacHeader: string, secret: string) {
  const expected = crypto
    .createHmac("sha256", secret)
    .update(rawBody, "utf8")
    .digest("base64");

  return crypto.timingSafeEqual(
    Buffer.from(hmacHeader, "base64"),
    Buffer.from(expected, "base64")
  );
}`,
  },
};

function resolveProvider(slug: string): ProviderDetail | null {
  const normalized = slug.trim().toLowerCase();
  if (!normalized || normalized.length > 80) return null;
  if (ANCHOR_PROVIDERS[normalized]) return ANCHOR_PROVIDERS[normalized];

  const displayName = normalized
    .split("-")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");

  return {
    slug: normalized,
    name: displayName,
    category: "Live Catalog Source",
    header: "X-HookStride-Signature",
    algorithm: "HMAC-SHA256",
    replayWindow: "Idempotent intake + retry backoff",
    summary: `Live ingestion, signature validation, fan-out routing, and DLQ replay support for ${displayName} webhooks.`,
    sampleEvents: ["event.created", "event.updated", "event.failed"],
    verifierCode: ANCHOR_PROVIDERS.stripe.verifierCode,
  };
}

export function generateStaticParams() {
  return Object.keys(ANCHOR_PROVIDERS).map((slug) => ({ slug }));
}

export default async function IntegrationDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const provider = resolveProvider(slug);
  if (!provider) notFound();

  return (
    <PublicShell>

      <main className="mx-auto max-w-5xl space-y-8 px-4 py-12 sm:px-6">
        <section className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] text-emerald-300">
              Live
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
              Constant-time check
            </span>
          </div>
          <pre className="overflow-x-auto p-4 font-mono text-xs text-emerald-300">
            <code>{provider.verifierCode}</code>
          </pre>
        </section>

        <section className="rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3">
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
        </section>
      </main>
    </PublicShell>
  );
}