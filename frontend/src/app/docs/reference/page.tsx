import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { publicMetadata } from "@/lib/public-metadata";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";
import { ReferenceContent } from "@/components/docs-reference-content";

export const metadata: Metadata = publicMetadata(
  "Complete API reference",
  "Hookstride API reference for events, destinations, usage, delivery attempts, idempotency and replay.",
  "/docs/reference",
);

export default async function ReferencePage() {
  const baseUrl = await docsApiBaseUrl();

  return (
    <DocsShell reference>
      <main id="main" className="max-w-5xl space-y-8">
        <Link
          href="/docs"
          className="inline-flex items-center gap-1.5 font-mono text-xs text-zinc-400 hover:text-zinc-100"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to developer guides
        </Link>
        <ReferenceContent baseUrl={baseUrl} />
        <DocsFooter overviewHref="/docs#overview" />
      </main>
    </DocsShell>
  );
}