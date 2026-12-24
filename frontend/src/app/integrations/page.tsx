import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";

import { PublicIntegrationDirectory } from "@/components/public-integration-directory";

export const metadata: Metadata = publicMetadata(
  "Webhook routing and integrations",
  "Connect your applications and supported webhook providers through one event routing and delivery layer, with flexible destination rules, fan-out, and original JSON or field mapping where available.",
  "/integrations",
);

export default function IntegrationsPage() { return <PublicIntegrationDirectory>
  <section id="payload-formats" aria-label="Routing and delivery formats" className="scroll-mt-36 rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3">
    <h2 id="routing-title" className="text-lg font-semibold text-zinc-100">Payload formats and transformations</h2>
    <p className="text-sm text-zinc-400">Where available, choose the standard envelope, original JSON, or a field map. Original JSON preserves the event data, not the original request bytes. Field maps use JSON fields and fixed values rather than scripts. The outgoing signature uses the destination’s own signing secret and covers the delivered bytes, separate from the upstream provider signature.</p>
    <p className="text-sm text-zinc-400">Multiple matching rules can route verified notifications to eligible destinations. Check source availability and the plan in your project.</p>
    <a className="text-sm text-orange-400 underline" href="/docs#payload-transformation">See the supported formats and setup.</a>
    <p><a className="text-sm text-orange-400 underline" href="https://status.hookstride.com/">Check service status</a></p>
    <p className="text-sm text-zinc-400">Paystack: prefer the endpoint's whsec_ signing secret for timestamped webhook verification. Legacy X-Paystack-Signature uses a full-access sk_ API key; assess the credential risk before using that compatibility mode.</p>
  </section>
</PublicIntegrationDirectory>; }
