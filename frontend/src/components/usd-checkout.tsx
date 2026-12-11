"use client";

import { useEffect, useRef, useState } from "react";
import { formatMoney } from "@/lib/display-currency";
import {
  FX_ATTRIBUTION, parseUsdOffers, parseUsdQuote, paystackDestination,
  type UsdOffer, type UsdQuote,
} from "@/lib/usd-checkout";

type Capability =
  | { state: "checking" | "legacy" | "unavailable" }
  | { state: "usd"; offers: UsdOffer[]; testMode: boolean };

export function useUsdCheckout(base: string): Capability {
  const [capability, setCapability] = useState<Capability>({ state: "checking" });
  useEffect(() => {
    const controller = new AbortController();
    setCapability({ state: "checking" });
    const timeout = window.setTimeout(() => {
      if (!controller.signal.aborted) setCapability({ state: "unavailable" });
      controller.abort();
    }, 6000);
    async function load() {
      try {
        const response = await fetch(base + "/usd-quote", { cache: "no-store", signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 404) { setCapability({ state: "legacy" }); return; }
        const raw = response.ok ? await response.json() : null;
        const offers = parseUsdOffers(raw);
        const expectedTestMode = window.location.origin === "https://hookstride-dev.quarjoba.workers.dev";
        const trustedMode = raw?.test_mode === expectedTestMode &&
          (expectedTestMode || window.location.origin === "https://hookstride.com");
        if (!controller.signal.aborted) setCapability(offers && trustedMode
          ? { state: "usd", offers, testMode: expectedTestMode } : { state: "unavailable" });
      } catch {
        if (!controller.signal.aborted) setCapability({ state: "unavailable" });
      } finally {
        window.clearTimeout(timeout);
      }
    }
    void load();
    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [base]);
  return capability;
}

type Props = {
  base: string;
  offers: UsdOffer[];
  activeTeam: boolean;
  flexCreditsRemain: boolean;
  blocked: boolean;
  checkoutReturnKey: string;
  testMode: boolean;
};

export function UsdCheckout({ base, offers, activeTeam, flexCreditsRemain, blocked, checkoutReturnKey, testMode }: Props) {
  const [bundles, setBundles] = useState(1);
  const [quote, setQuote] = useState<{ offer: UsdOffer; details: UsdQuote } | null>(null);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [notice, setNotice] = useState("");
  const lock = useRef(false);
  const flex = offers.filter(offer => offer.plan_code === "flex");
  const available = offers.filter(offer => offer.plan_code === "team" || offer.flex_bundles === bundles);
  const dollars = (offer: UsdOffer) => formatMoney("USD", offer.list_amount_minor / 100);

  useEffect(() => {
    if (!quote) return;
    const timer = window.setTimeout(() => {
      setQuote(null);
      setNotice("The quote expired. Request a new quote to continue.");
    }, Math.max(0, Date.parse(quote.details.expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [quote]);

  async function requestQuote(offer: UsdOffer) {
    if (blocked || unknown || lock.current) return;
    lock.current = true;
    setBusy(true);
    setQuote(null);
    setNotice("");
    try {
      const response = await fetch(base + "/usd-quote", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_code: offer.plan_code, flex_bundles: offer.flex_bundles }),
      });
      const raw = response.ok ? await response.json() : null;
      const details = raw?.test_mode === testMode ? parseUsdQuote(raw, offer) : null;
      if (!details) {
        setNotice("Could not get an exact charge. Try requesting a new quote.");
        return;
      }
      setQuote({ offer, details });
    } catch {
      setNotice("Could not get an exact charge. Try requesting a new quote.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  async function confirm() {
    if (!quote || lock.current || blocked || unknown) return;
    if (Date.parse(quote.details.expires_at) <= Date.now()) {
      setQuote(null);
      setNotice("The quote expired. Request a new quote to continue.");
      return;
    }
    lock.current = true;
    setBusy(true);
    setNotice("");
    let redirecting = false;
    try {
      const response = await fetch(base + "/usd-checkout", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quote_id: quote.details.quote_id }),
      });
      if (response.status === 409) {
        setQuote(null);
        setNotice("The quote changed or expired. Request and review a new quote.");
        return;
      }
      const destination = response.ok ? paystackDestination(await response.json()) : null;
      if (!destination) throw new Error("Checkout unconfirmed.");
      sessionStorage.setItem(checkoutReturnKey, "1");
      window.location.assign(destination);
      redirecting = true;
    } catch {
      setUnknown(true);
      setQuote(null);
      setNotice("Checkout was not confirmed. Check payment history before trying again.");
    } finally {
      if (!redirecting) {
        lock.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <div aria-label={testMode ? "USD test checkout" : "USD checkout"}>
      <p className="workspace-muted mb-3">
        <strong>Upgrading from Free?</strong> Unused Free allowance does not become paid credits.
        Flex uses purchased credits, and Team has its own prepaid allowance.
      </p>
      <div className="workspace-plan-grid billing-plan-options">
        {available.filter(offer => !activeTeam || offer.plan_code === "team").map(offer => (
          <article className="workspace-plan billing-plan-row" key={offer.plan_code}>
            <div className="billing-plan-copy">
              <h3>{offer.plan_code === "flex" ? "Flex" : "Team"}</h3>
              {offer.plan_code === "flex" && <label className="workspace-field">
                <span>Credits to buy</span>
                <select value={bundles} disabled={busy || unknown} onChange={event => {
                  setBundles(Number(event.target.value));
                  setQuote(null);
                  setNotice("");
                }}>
                  {flex.map(pack => <option key={pack.flex_bundles} value={pack.flex_bundles}>
                    {dollars(pack)} · {pack.credits_per_purchase.toLocaleString("en-GB")} credits
                  </option>)}
                </select>
              </label>}
            </div>
            <div className="billing-plan-controls">
              <span className="billing-offer-price">
                <span>{dollars(offer)}</span>
                <span>{offer.plan_code === "team" ? " / 30 days" : " / " +
                  offer.credits_per_purchase.toLocaleString("en-GB") + " event credits"}</span>
                {offer.plan_code === "team" && <small>{offer.monthly_event_quota?.toLocaleString("en-GB")} event units per paid period</small>}
              </span>
              {offer.plan_code === "team" && flexCreditsRemain && !activeTeam
                ? <span className="workspace-muted">Use remaining Flex credits first</span>
                : <button type="button" className="workspace-button"
                  disabled={busy || unknown || blocked}
                  onClick={() => void requestQuote(offer)}>
                  {activeTeam ? "Get Team renewal quote" : "Get " + (offer.plan_code === "team" ? "Team" : "Flex") + " quote"}
                </button>}
            </div>
          </article>
        ))}
      </div>
      {quote && <section className="workspace-card" aria-label="Review checkout quote">
        <h3>Review checkout quote</h3>
        <p>USD price: <strong>{dollars(quote.offer)}</strong></p>
        <p>Paystack charge: <strong>{formatMoney("GHS", quote.details.amount_minor / 100)}</strong></p>
        <p className="workspace-muted">{testMode ? "Paystack test mode. No real charge." : "This exact amount will be charged in GHS. Confirm only if you accept the amount and plan."}</p>
        {quote.offer.plan_code === "team" && (
          <p className="workspace-muted">This checkout does not enable automatic renewal.</p>
        )}
        <p className="workspace-muted">
          Quote expires {new Date(quote.details.expires_at).toLocaleTimeString()}.
        </p>
        <div className="mt-4 grid gap-3">
          <button type="button" className="workspace-button" disabled={busy || blocked || unknown}
            onClick={() => void confirm()}>Confirm and continue to Paystack</button>
          <button type="button" className="workspace-button workspace-button-alt" disabled={busy}
            onClick={() => setQuote(null)}>Cancel</button>
        </div>
        <p className="workspace-muted mt-3">
          <a className="underline" href={FX_ATTRIBUTION} target="_blank" rel="noopener noreferrer">
            Rates by ExchangeRate-API
          </a>
        </p>
      </section>}
      {notice && <p role="status">{notice}</p>}
    </div>
  );
}
