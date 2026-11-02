import type { Metadata } from "next";
import { DocsShell } from "@/components/docs-shell";
import { ReferenceContent } from "@/components/docs-reference-content";

export const metadata: Metadata = { title: "Complete API reference" };

export default function ReferencePage() {
  return <DocsShell reference>
    <main id="main" className="main-inner hs-docs-reference"><ReferenceContent/></main>
  </DocsShell>;
}
