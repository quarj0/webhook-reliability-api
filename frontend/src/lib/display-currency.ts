export const DISPLAY_CURRENCIES = ["GHS", "USD", "EUR"] as const;
export type DisplayCurrency = (typeof DISPLAY_CURRENCIES)[number];
export type CurrencyChoice = DisplayCurrency;
export type DisplayRates = { USD: number; EUR: number; updatedAt: string };

/** Plans settle in Ghanaian cedis; USD is the default display estimate.
 *  Visitors can switch currencies without any location inference. */
export const DEFAULT_DISPLAY_CURRENCY: DisplayCurrency = "USD";
export const SETTLEMENT_CURRENCY = "GHS" as const;
export const CURRENCY_NAMES: Record<DisplayCurrency, string> = {
  GHS: "Ghanaian cedi",
  USD: "US dollar",
  EUR: "Euro",
};
export function validCurrencyChoice(value: unknown): value is DisplayCurrency {
  return DISPLAY_CURRENCIES.includes(value as DisplayCurrency);
}
export function formatMoney(currency: string, major: number) {
  return new Intl.NumberFormat("en", {
    style: "currency",
    currency,
    currencyDisplay: "code",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(major);
}
export function displayPrice(
  major: number,
  settlementCurrency: string,
  selected: DisplayCurrency,
  rates: DisplayRates | null,
) {
  if (settlementCurrency !== "GHS" || selected === "GHS" || major === 0) {
    return {
      amount: major,
      currency:
        major === 0 && settlementCurrency === "GHS"
          ? selected
          : settlementCurrency,
      estimated: false,
    };
  }
  const rate = rates?.[selected];
  return rate
    ? { amount: major * rate, currency: selected, estimated: true }
    : { amount: major, currency: settlementCurrency, estimated: false };
}
/** Convert a USD list price for display only; checkout does not use this feed. */
export function displayUsdListPrice(
  major: number, selected: DisplayCurrency, rates: DisplayRates | null,
) {
  if (major === 0) return { amount: 0, currency: selected, estimated: false };
  if (selected === "USD" || !rates || rates.USD <= 0 || !Number.isFinite(rates.USD)) {
    return { amount: major, currency: "USD", estimated: false };
  }
  const equivalent = (major / rates.USD) * (selected === "GHS" ? 1 : rates.EUR);
  // Offer display is in minor units. Avoid falling below an exact half cent
  // solely through binary floating-point division (e.g. 16.99 / 0.08).
  const minor = Math.round((equivalent + Number.EPSILON * equivalent) * 100);
  return Number.isSafeInteger(minor) && minor > 0
    ? { amount: minor / 100, currency: selected, estimated: true }
    : { amount: major, currency: "USD", estimated: false };
}

/** Payment history shows a presentation estimate, never a new settlement amount. */
export function paymentHistoryDisplay(
  amountMinor: number,
  settlementCurrency: string,
  selected: DisplayCurrency,
  rates: DisplayRates | null,
): { label: string; estimated: boolean } {
  const major = amountMinor / 100;
  // A recorded zero still belongs to the actual settlement currency.
  const shown = major === 0
    ? { amount: major, currency: settlementCurrency, estimated: false }
    : displayPrice(major, settlementCurrency, selected, rates);
  const amount = formatMoney(shown.currency, shown.amount).replace(/\u00a0/g, " ");
  return { label: (shown.estimated ? "≈ " : "") + amount, estimated: shown.estimated };
}

export function parseDisplayRates(
  value: unknown,
  now = Date.now(),
): DisplayRates | null {
  if (!value || typeof value !== "object") return null;
  const data = value as Record<string, unknown>;
  const stamp = Number(data.time_last_update_unix) * 1000;
  const rates = data.rates as Record<string, unknown> | undefined;
  if (
    data.result !== "success" ||
    data.base_code !== "GHS" ||
    !rates ||
    rates.GHS !== 1 ||
    !Number.isFinite(stamp) ||
    stamp > now + 3_600_000 ||
    now - stamp > 72 * 3_600_000 ||
    ![rates.USD, rates.EUR].every(
      (rate) =>
        typeof rate === "number" &&
        Number.isFinite(rate) &&
        rate > 0 &&
        rate < 1000,
    )
  )
    return null;
  return {
    USD: rates.USD as number,
    EUR: rates.EUR as number,
    updatedAt: new Date(stamp).toISOString(),
  };
}

/** Convert a USD list price for display only; checkout does not use this feed. */
export function displayUsdListPrice(
  major: number, selected: DisplayCurrency, rates: DisplayRates | null,
) {
  if (major === 0) return { amount: 0, currency: selected, estimated: false };
  if (selected === "USD" || !rates || rates.USD <= 0 || !Number.isFinite(rates.USD)) {
    return { amount: major, currency: "USD", estimated: false };
  }
  const equivalent = (major / rates.USD) * (selected === "GHS" ? 1 : rates.EUR);
  // Offer display is in minor units. Avoid falling below an exact half cent
  // solely through binary floating-point division (e.g. 16.99 / 0.08).
  const minor = Math.round((equivalent + Number.EPSILON * equivalent) * 100);
  return Number.isSafeInteger(minor) && minor > 0
    ? { amount: minor / 100, currency: selected, estimated: true }
    : { amount: major, currency: "USD", estimated: false };
}

