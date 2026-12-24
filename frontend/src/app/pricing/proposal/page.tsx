import type { Metadata } from "next";
import ContinuityPricingProposal from "@/components/continuity-pricing-proposal";

export const metadata: Metadata = {
  title: "Draft pricing proposal — Hookstride",
  description: "Non-payable candidate pricing and capacity estimator for review.",
  robots: { index: false, follow: false, noarchive: true },
};

export default function PricingProposalPage() {
  return <ContinuityPricingProposal />;
}
