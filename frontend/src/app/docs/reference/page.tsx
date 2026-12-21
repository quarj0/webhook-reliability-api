import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";
import { ReferenceContent } from "@/components/docs-reference-content";

export const metadata: Metadata = publicMetadata(
  "Complete API reference",
  "Hookstride API reference for events, destinations, usage, delivery attempts, idempotency and replay.",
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
