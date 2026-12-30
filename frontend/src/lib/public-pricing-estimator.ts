export type PricingOffer = {
  freeAllowance: number; flexCredits: number; flexPriceMinor: number;
  teamAllowance: number; teamPriceMinor: number; usdList: boolean;
  live: boolean; sandbox: boolean;
};
export function estimatePublicPricing(baseEvents: number, fanOutTargets: number, incoming: boolean, offer: PricingOffer) {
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
