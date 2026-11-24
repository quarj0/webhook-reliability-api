"use client";

import { createContext, useContext, useEffect, useId, useState, type ReactNode } from "react";
import { displayPrice, formatMoney, validCurrencyChoice, type CurrencyChoice, type DisplayCurrency, type DisplayRates } from "@/lib/display-currency";

const CurrencyContext = createContext<{ currency: DisplayCurrency; rates: DisplayRates | null;
  choice: CurrencyChoice; choose: (value: CurrencyChoice) => void; loaded: boolean } | null>(null);
const STORAGE_KEY = "hookstride:display-currency:v1";
export function DisplayCurrencyProvider({ children }: { children: ReactNode }) {
  const [choice, setChoice] = useState<CurrencyChoice>("auto");
  const [local, setLocal] = useState<DisplayCurrency>("USD");
  const [rates, setRates] = useState<DisplayRates | null>(null);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Restore browser-only currency preferences.
    try { const saved = localStorage.getItem(STORAGE_KEY); if (validCurrencyChoice(saved)) setChoice(saved); } catch { /* storage can be unavailable */ }
    void fetch("/api/display-currency", { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error("Unavailable");
      const data = await response.json();
      if (controller.signal.aborted) return;
      if (["GHS", "USD", "EUR"].includes(data.currency)) setLocal(data.currency);
      if (data.rates && [data.rates.USD, data.rates.EUR].every((value: unknown) => typeof value === "number" && Number.isFinite(value) && value > 0)
          && typeof data.rates.updatedAt === "string") setRates(data.rates);
    }).catch(() => {}).finally(() => { if (!controller.signal.aborted) setLoaded(true); });
    return () => controller.abort();
  }, []);
  function choose(value: CurrencyChoice) {
    setChoice(value);
    try { localStorage.setItem(STORAGE_KEY, value); } catch { /* preference is optional */ }
  }
  return <CurrencyContext.Provider value={{ currency: choice === "auto" ? local : choice, rates, choice, choose, loaded }}>{children}</CurrencyContext.Provider>;
}
function useDisplayCurrency() {
  const value = useContext(CurrencyContext);
  if (!value) throw new Error("Display currency provider missing");
  return value;
}
export function CurrencyControls() {
  const { choice, choose, rates, loaded } = useDisplayCurrency();
  const id = useId();
  return <div className="currency-controls">
    <label htmlFor={id}>Display currency</label>
    <select id={id} value={choice} onChange={event => { if (validCurrencyChoice(event.target.value)) choose(event.target.value); }}>
      <option value="auto">Automatic (by location)</option>
      <option value="GHS">GHS — Ghanaian cedi</option><option value="USD">USD — US dollar</option><option value="EUR">EUR — Euro</option>
    </select>
    <details className="currency-info"><summary>About currency conversion</summary>
      <p>Converted USD and EUR prices are estimates. GHS plans are charged in Ghanaian cedis. Your bank converts the charge into your card’s currency; its exchange rate and fees may differ.</p>
      {rates ? <p>Reference rates dated {rates.updatedAt.slice(0, 10)} · <a href="https://www.exchangerate-api.com" target="_blank" rel="noreferrer">Rates by ExchangeRate-API</a>.</p>
        : <p>{loaded ? "Conversion is unavailable. Exact GHS prices are shown." : "Loading estimated equivalents. Exact GHS prices remain available."}</p>}
    </details>
  </div>;
}
export function DisplayPrice({ amount, settlementCurrency = "GHS" }: { amount: number; settlementCurrency?: string }) {
  const { currency, rates } = useDisplayCurrency();
  const display = displayPrice(amount, settlementCurrency, currency, rates);
  return <span className="display-price"><span>{display.estimated ? "≈ " : ""}{formatMoney(display.currency, display.amount)}</span>
    {display.estimated && <small>Estimated · charged {formatMoney(settlementCurrency, amount)}</small>}
  </span>;
}
