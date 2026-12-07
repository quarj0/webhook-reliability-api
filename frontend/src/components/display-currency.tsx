"use client";

import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  CURRENCY_NAMES,
  DEFAULT_DISPLAY_CURRENCY,
  DISPLAY_CURRENCIES,
  SETTLEMENT_CURRENCY,
  displayPrice,
  formatMoney,
  validCurrencyChoice,
  type DisplayCurrency,
  type DisplayRates,
} from "@/lib/display-currency";

const CurrencyContext = createContext<{
  currency: DisplayCurrency;
  rates: DisplayRates | null;
  choose: (value: DisplayCurrency) => void;
  loaded: boolean;
} | null>(null);
const STORAGE_KEY = "hookstride:display-currency:v1";

export function DisplayCurrencyProvider({ children }: { children: ReactNode }) {
  const [currency, setCurrency] = useState<DisplayCurrency>(
    DEFAULT_DISPLAY_CURRENCY,
  );
  const [rates, setRates] = useState<DisplayRates | null>(null);
  const [failed, setFailed] = useState(false);
  const [preferenceLoaded, setPreferenceLoaded] = useState(false);
  const requested = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
     
    let active = true;
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(STORAGE_KEY);
    } catch {
      /* storage can be unavailable */
    }
    // Restore the preference before deciding whether rates are needed.
    void Promise.resolve().then(() => {
      if (!active) return;
      if (validCurrencyChoice(saved)) setCurrency(saved);
      setPreferenceLoaded(true);
    });
    return () => {
      active = false;
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    // Only settlement prices can be displayed without exchange rates.
    if (!preferenceLoaded || currency === SETTLEMENT_CURRENCY || requested.current)
      return;
    requested.current = true;
    void fetch("/api/display-currency")
      .then(async (response) => {
        if (!response.ok) throw new Error("Unavailable");
        const data = await response.json();
        const valid =
          data.rates &&
          [data.rates.USD, data.rates.EUR].every(
            (value: unknown) =>
              typeof value === "number" && Number.isFinite(value) && value > 0,
          ) &&
          typeof data.rates.updatedAt === "string";
        if (!mounted.current) return;
        if (valid) setRates(data.rates);
        else setFailed(true);
      })
      .catch(() => {
        if (mounted.current) setFailed(true);
      });
  }, [currency, preferenceLoaded]);
  function choose(value: DisplayCurrency) {
    setCurrency(value);
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      /* preference is optional */
    }
  }
  return (
    <CurrencyContext.Provider
      value={{ currency, rates, choose, loaded: rates !== null || failed }}
    >
      {children}
    </CurrencyContext.Provider>
  );
}
function useDisplayCurrency() {
  const value = useContext(CurrencyContext);
  if (!value) throw new Error("Display currency provider missing");
  return value;
}
export function CurrencyControls({ compact = false }: { compact?: boolean } = {}) {
  const { currency, choose, rates, loaded } = useDisplayCurrency();
  const name = useId();
  const labelId = useId();
  return (
    <div className="currency-controls">
      <span id={labelId} className="currency-label">
        Display currency
      </span>
      <div
        className="currency-options"
        role="radiogroup"
        aria-labelledby={labelId}
      >
        {DISPLAY_CURRENCIES.map((code) => (
          <label
            key={code}
            className={
              "currency-option" + (code === currency ? " is-selected" : "")
            }
          >
            <input
              type="radio"
              name={name}
              value={code}
              checked={code === currency}
              onChange={() => choose(code)}
            />
            <span className="currency-code">{code}</span>
            <span className="currency-name">{CURRENCY_NAMES[code]}</span>
          </label>
        ))}
      </div>
      <p className="sr-only" role="status">
        {currency === SETTLEMENT_CURRENCY
          ? "Showing exact prices in Ghanaian cedis."
          : rates
            ? "Showing estimated prices in " + CURRENCY_NAMES[currency] + "."
            : loaded
              ? "Conversion is unavailable. Exact GHS prices are shown."
              : "Loading estimated equivalents. Exact GHS prices remain available."}
      </p>
      <details className="currency-info">
        <summary>About currency conversion</summary>
        <p>
          {compact ? (
            <>Your bank converts the charge into your card’s currency. Its exchange rate and fees may differ.</>
          ) : (
            <>Converted USD and EUR prices are estimates. GHS plans are charged in Ghanaian cedis. Your bank converts the charge into your card’s currency; its exchange rate and fees may differ.</>
          )}
        </p>
        {currency === SETTLEMENT_CURRENCY ? (
          <p>
            {!compact && <>Prices are shown in Ghanaian cedis, the currency you are charged in.{" "}</>}
            Choose USD or EUR to see estimated equivalents.
          </p>
        ) : rates ? (
          <p>
            Reference rates dated {rates.updatedAt.slice(0, 10)} ·{" "}
            <a
              href="https://www.exchangerate-api.com"
              target="_blank"
              rel="noreferrer"
            >
              Rates by ExchangeRate-API
            </a>
            .
          </p>
        ) : (
          <p>
            {loaded
              ? "Conversion is unavailable. Exact GHS prices are shown."
              : "Loading estimated equivalents. Exact GHS prices remain available."}
          </p>
        )}
      </details>
    </div>
  );
}
export function DisplayPrice({
  amount,
  settlementCurrency = SETTLEMENT_CURRENCY,
  compact = false,
}: {
  amount: number;
  settlementCurrency?: string;
  compact?: boolean;
}) {
  const { currency, rates } = useDisplayCurrency();
  const display = displayPrice(amount, settlementCurrency, currency, rates);
  return (
    <span className="display-price">
      <span>
        {display.estimated ? "≈ " : ""}
        {formatMoney(display.currency, display.amount)}
      </span>
      {display.estimated && !compact && (
        <small>
          Estimated · charged {formatMoney(settlementCurrency, amount)}
        </small>
      )}
    </span>
  );
}
