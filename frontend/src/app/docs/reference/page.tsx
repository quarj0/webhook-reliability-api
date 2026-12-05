import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";
import { ReferenceContent } from "@/components/docs-reference-content";

export const metadata: Metadata = publicMetadata(
  "Webhook API Reference",
  "Explore Hookstride API endpoints for sending webhooks, inspecting delivery attempts, managing destinations, and replaying failed events.",
  "/docs/reference",
);

export default function ReferencePage() {
  return (
    <DocsShell reference>
      <main id="main" className="main-inner hs-docs-reference">
        <ReferenceContent />
        <DocsFooter overviewHref="/docs#overview" />
      </main>
    </DocsShell>
  );
}
