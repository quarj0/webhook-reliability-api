import type { Metadata } from "next";
import { DocsShell } from "@/components/docs-shell";
import { DocsFooter } from "@/components/docs-footer";
import { ReferenceContent } from "@/components/docs-reference-content";

export const metadata: Metadata = {
  title: "Complete API reference",
  alternates: { canonical: "/docs/reference" },
};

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
