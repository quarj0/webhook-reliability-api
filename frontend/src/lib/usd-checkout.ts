export const FX_ATTRIBUTION = "https://www.exchangerate-api.com";

type JsonRecord = Record<string, unknown>;
export type UsdOffer = {
  plan_code: "flex" | "team";
  flex_bundles: number;
  list_amount_minor: number;
  list_currency: "USD";
  credits_per_purchase: number;
  monthly_event_quota: number | null;
};
export type UsdQuote = {
  paymentMode?: "live" | "test";
  teamRenewalAvailable?: boolean;
  quote_id: string;
  amount_minor: number;
  expires_at: string;
};

function object(value: unknown): JsonRecord | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as JsonRecord : null;
}

function integer(value: unknown, min: number, max = 2_147_483_647): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}

function parseOffer(value: unknown): UsdOffer | null {
  const o = object(value);
  if (!o || o.list_currency !== "USD" || !integer(o.list_amount_minor, 1) ||
      !integer(o.flex_bundles, 1, 40) || !integer(o.credits_per_purchase, 0)) return null;
  if (o.plan_code === "flex" && o.monthly_event_quota === null && o.credits_per_purchase > 0) {
    return { plan_code: "flex", flex_bundles: o.flex_bundles, list_amount_minor: o.list_amount_minor,
      list_currency: "USD", credits_per_purchase: o.credits_per_purchase, monthly_event_quota: null };
  }
  if (o.plan_code === "team" && o.flex_bundles === 1 && o.credits_per_purchase === 0 &&
      integer(o.monthly_event_quota, 1)) {
    return { plan_code: "team", flex_bundles: 1, list_amount_minor: o.list_amount_minor,
      list_currency: "USD", credits_per_purchase: 0, monthly_event_quota: o.monthly_event_quota };
  }
  return null;
}

export function parseUsdOffers(value: unknown): UsdOffer[] | null {
  const o = object(value);
  if (!o || o.settlement_currency !== "GHS" || o.auto_renew !== false ||
      o.rates_attribution_url !== FX_ATTRIBUTION ||
      !Array.isArray(o.offers) || o.offers.length < 2 || o.offers.length > 21) return null;
  const offers = o.offers.map(parseOffer);
  if (offers.some(offer => offer === null)) return null;
  const valid = offers as UsdOffer[];
  const flex = valid.filter(offer => offer.plan_code === "flex")
    .sort((left, right) => left.flex_bundles - right.flex_bundles);
  const team = valid.filter(offer => offer.plan_code === "team");
  const packs = [1, 4, 10, 40];
  const current = flex.length === packs.length && flex.every((offer, index) =>
    offer.flex_bundles === packs[index] && offer.credits_per_purchase === packs[index] * 25000);
  const legacy = flex.every((offer, index) => offer.flex_bundles === index + 1);
  if (team.length !== 1 || !flex.length || (!current && !legacy)) {
    return null;
  }
  return [...flex, ...team];
}

export function parseUsdQuote(value: unknown, selected: UsdOffer, now = Date.now()): UsdQuote | null {
  const o = object(value);
  const offer = parseOffer(o);
  if (o?.payment_mode !== undefined && o.payment_mode !== "live" && o.payment_mode !== "test") return null;
  if (!o || !offer || offer.plan_code !== selected.plan_code ||
      offer.flex_bundles !== selected.flex_bundles || offer.list_amount_minor !== selected.list_amount_minor ||
      offer.credits_per_purchase !== selected.credits_per_purchase ||
      offer.monthly_event_quota !== selected.monthly_event_quota ||
      o.currency !== "GHS" || o.rates_attribution_url !== FX_ATTRIBUTION ||
      !integer(o.amount_minor, 1) || typeof o.quote_id !== "string" ||
      !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(o.quote_id) ||
      typeof o.expires_at !== "string") return null;
  const expiresAt = Date.parse(o.expires_at);
  if (!Number.isFinite(expiresAt) || expiresAt <= now || expiresAt > now + 660_000) return null;
  return { paymentMode: o.payment_mode, ...(offer.plan_code === "team" && o.team_renewal_available === true ? { teamRenewalAvailable: true } : {}), quote_id: o.quote_id, amount_minor: o.amount_minor, expires_at: o.expires_at };
}

export function paystackDestination(value: unknown): string | null {
  const o = object(value);
  if (!o || typeof o.authorization_url !== "string" || o.authorization_url.length > 2048) return null;
  try {
    const url = new URL(o.authorization_url);
    if (url.protocol === "https:" && !url.username && !url.password && !url.port &&
        (url.hostname === "paystack.com" || url.hostname.endsWith(".paystack.com"))) return url.toString();
  } catch {
    // Treat non-URLs like any other unconfirmed checkout response.
  }
  return null;
}
