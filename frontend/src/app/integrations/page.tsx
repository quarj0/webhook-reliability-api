import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";

import { PublicIntegrationDirectory } from "@/components/public-integration-directory";

export const metadata: Metadata = publicMetadata(
  "Webhook routing and integrations",
  "Connect your applications and supported webhook providers through one event routing and delivery layer, with flexible destination rules and fan-out.",
  "/integrations",
);

export default function IntegrationsPage() {
  return <PublicIntegrationDirectory paystackGuidance="Prefer the endpoint’s whsec_ signing secret for timestamped webhook verification. The legacy X-Paystack-Signature uses HMAC-SHA512 and requires a full-access sk_ API key; assess the credential risk before using that compatibility mode." />;
}
