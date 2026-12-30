import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";

import { PublicIntegrationDirectory } from "@/components/public-integration-directory";

export const metadata: Metadata = publicMetadata(
  "Webhook routing and integrations",
  "Connect your applications and supported webhook providers through one event routing and delivery layer, with flexible destination rules, fan-out and original JSON or field mapping where available.",
  "/integrations",
);

export default function IntegrationsPage() {
  return <PublicIntegrationDirectory />;
}
