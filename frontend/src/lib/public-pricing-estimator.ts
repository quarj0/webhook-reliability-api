// Published USD list estimates. Never use these values to initialize checkout.
export const FREE_ALLOWANCE_EVENTS = 50_000;
export const FLEX_BUNDLE_EVENTS = 25_000;
export const FLEX_BUNDLE_CENTS = 299;
export const TEAM_ALLOWANCE_EVENTS = 250_000;
export const TEAM_PRICE_CENTS = 1699;
export type PricingOffer = {
  freeAllowance: number; flexCredits: number; flexPriceMinor: number;
  teamAllowance: number; teamPriceMinor: number; usdList: boolean;
  live: boolean; sandbox: boolean;
};
export const LIST_ESTIMATE: PricingOffer = {
  freeAllowance: FREE_ALLOWANCE_EVENTS, flexCredits: FLEX_BUNDLE_EVENTS, flexPriceMinor: FLEX_BUNDLE_CENTS,
  teamAllowance: TEAM_ALLOWANCE_EVENTS, teamPriceMinor: TEAM_PRICE_CENTS,
  usdList: true, live: false, sandbox: false,
};
export function estimatePublicPricing(baseEvents: number, fanOutTargets: number, incoming = false, offer: PricingOffer = LIST_ESTIMATE) {
  const events = Number.isSafeInteger(baseEvents) ? Math.max(0, Math.min(1_000_000, baseEvents)) : 0;
  const destinations = Number.isSafeInteger(fanOutTargets) ? Math.max(1, Math.min(8, fanOutTargets)) : 1;
  const billableEvents = events * (incoming ? 1 : destinations);
  const flexBundles = Math.max(1, Math.ceil(billableEvents / offer.flexCredits));
  const flexCents = flexBundles * offer.flexPriceMinor;
  const teamExtraBundles = Math.ceil(Math.max(0, billableEvents - offer.teamAllowance) / offer.flexCredits);
  // Conditional comparison only: an eligible Flex subscription can coexist with Team
  // at workspace level, but a single active Team subscription cannot switch to Flex.
  const teamPlusFlexCents = offer.teamPriceMinor + teamExtraBundles * offer.flexPriceMinor;
  const recommended = billableEvents <= offer.freeAllowance && destinations <= 3
    ? "Free"
    : billableEvents <= offer.teamAllowance && offer.teamPriceMinor < flexCents
      ? "Team"
      : "Flex";
  return { billableEvents, flexBundles, flexCents, teamExtraBundles, teamPlusFlexCents, recommended };
}
