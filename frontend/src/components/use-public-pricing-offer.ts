"use client";
import { useEffect, useState } from "react";
import { DEV_USD_LIST_CENTS, parsePublicBillingCatalog, requestsDevUsdList } from "@/lib/public-billing-catalog";
import { LIST_ESTIMATE, type PricingOffer } from "@/lib/public-pricing-estimator";

// Existing first-party no-store public catalog. Never replaces authenticated checkout.
export function usePublicPricingOffer(): PricingOffer {
  const [offer, setOffer] = useState(LIST_ESTIMATE);
  useEffect(() => {
    let controller: AbortController | undefined;
    function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      setOffer(LIST_ESTIMATE);
      void fetch("/api/public-billing-catalog", { cache: "no-store", credentials: "omit", signal })
        .then(async (response) => response.ok ? await response.json() as unknown : null)
        .then((raw) => {
          const catalog = parsePublicBillingCatalog(raw);
          if (signal.aborted || !catalog) return;
          const sandbox = requestsDevUsdList(raw);
          // Reject implausibly large catalog values before integer unit arithmetic.
          if ([catalog.team.amount_minor, catalog.flex.amount_minor].some(amount => amount > Math.floor(Number.MAX_SAFE_INTEGER / 8_000_001))) return;
          setOffer({
            freeAllowance: catalog.free.monthly_event_quota, flexCredits: catalog.flex.credits_per_purchase,
            flexPriceMinor: sandbox ? DEV_USD_LIST_CENTS.flex : catalog.flex.amount_minor,
            teamAllowance: catalog.team.monthly_event_quota, teamPriceMinor: sandbox ? DEV_USD_LIST_CENTS.team : catalog.team.amount_minor,
            usdList: sandbox, live: true, sandbox,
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
export function pricingBasisNote(offer: PricingOffer): string {
  if (offer.sandbox) return "Sandbox USD list prices; Billing confirms the exact GHS amount for a test payment.";
  if (offer.live) return "Current public catalog. Your workspace’s verified checkout confirms the available price and allowance.";
  return "Public catalog unavailable: published USD list estimates only, not a checkout quote. Review your workspace’s verified price, allowance and eligibility before purchasing.";
}
