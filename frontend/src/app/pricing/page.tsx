import type { Metadata } from "next";
import { publicMetadata } from "@/lib/public-metadata";
import HookstridePricingPage from "@/components/public-pricing-redesign";
export const metadata: Metadata = publicMetadata(
  "Webhook pricing and event estimator",
  "Estimate your webhook event allowance and prepaid Flex or Team budget.",
  "/pricing",
);
export default function PricingPage() {
  return <HookstridePricingPage />;
}
