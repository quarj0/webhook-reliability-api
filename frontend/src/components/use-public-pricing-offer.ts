"use client";
import { useEffect, useState } from "react";
import { parsePublicBillingCatalog } from "@/lib/public-billing-catalog";
import { type PricingOffer } from "@/lib/public-pricing-estimator";

// Existing first-party no-store public catalog. Never replaces authenticated checkout.
export function usePublicPricingOffer(): PricingOffer | null {
  const [offer, setOffer] = useState<PricingOffer | null>(null);
  useEffect(() => {
    let controller: AbortController | undefined;
    function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      setOffer(null);
      void fetch("/api/public-billing-catalog", { cache: "no-store", credentials: "omit", signal })
        .then(async (response) => response.ok ? await response.json() as unknown : null)
        .then((raw) => {
          const catalog = parsePublicBillingCatalog(raw);
          if (signal.aborted || !catalog) return;
          // Reject implausibly large catalog values before integer unit arithmetic.
          if ([catalog.team.amount_minor, catalog.flex.amount_minor].some(amount => amount > Math.floor(Number.MAX_SAFE_INTEGER / 8_000_001))) return;
          setOffer({
            freeAllowance: catalog.free.monthly_event_quota, flexCredits: catalog.flex.credits_per_purchase,
            flexPriceMinor: catalog.flex.amount_minor,
            teamAllowance: catalog.team.monthly_event_quota, teamPriceMinor: catalog.team.amount_minor,
            usdList: false, live: true, sandbox: false,
          });
        })
        .catch(() => {});
    }
    function restore(event: PageTransitionEvent) { if (event.persisted) refresh(); }
    refresh(); window.addEventListener("focus", refresh); window.addEventListener("pageshow", restore);
    return () => { controller?.abort(); window.removeEventListener("focus", refresh); window.removeEventListener("pageshow", restore); };
  }, []);
  return offer;
}
export function pricingBasisNote(offer: PricingOffer | null): string {
  return offer ? "Current public catalog. Your workspace’s verified checkout confirms eligibility, price and allowance." : "Current pricing could not be verified. Sign in to check your workspace’s available options.";
}
