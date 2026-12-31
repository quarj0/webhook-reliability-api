"use client";

import { useEffect, useRef, useState } from "react";
import { formatMoney } from "@/lib/display-currency";
import {
  FX_ATTRIBUTION, parseUsdOffers, parseUsdQuote, paystackDestination,
  type UsdOffer, type UsdQuote,
} from "@/lib/usd-checkout";

type Capability =
  | { state: "checking" | "legacy" | "unavailable" }
  | { state: "sandbox"; offers: UsdOffer[] };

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
        const offers = response.ok ? parseUsdOffers(await response.json()) : null;
        if (!controller.signal.aborted) setCapability(offers ? { state: "sandbox", offers } : { state: "unavailable" });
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
};

export function useSandboxCheckout({ base, offers, activeTeam, flexCreditsRemain, blocked, checkoutReturnKey }: Props) {
  const [amount, setAmount] = useState<string | null>(null);
  const [consentQuote, setConsentQuote] = useState<string | null>(null);
  const [quote, setQuote] = useState<{ offer: UsdOffer; details: UsdQuote } | null>(null);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [notice, setNotice] = useState("");
  const lock = useRef(false);
  const flex = offers.filter(offer => offer.plan_code === "flex");
  const credits = amount ?? String(flex[0]?.credits_per_purchase ?? "");
  const selected = flex.find(pack => String(pack.credits_per_purchase) === credits);
  const team = offers.find(offer => offer.plan_code === "team");
  const disabled = blocked || busy || unknown;
  const ineligible = (offer: UsdOffer) => activeTeam ? offer.plan_code === "flex" : offer.plan_code === "team" && flexCreditsRemain;
  function select(value: string) {
    if (lock.current || unknown) return;
    setAmount(value);
    setQuote(null);
    setNotice("");
  }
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
    if (disabled || lock.current || ineligible(offer)) return;
    lock.current = true;
    setBusy(true);
    setQuote(null);
    setNotice("");
    try {
      const response = await fetch(base + "/usd-quote", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_code: offer.plan_code, flex_bundles: offer.flex_bundles }),
      });
      const details = response.ok ? parseUsdQuote(await response.json(), offer) : null;
      if (!details) {
        setNotice("Could not get an exact charge. Try requesting a new quote.");
        return;
      }
      setConsentQuote(null);
      setQuote({ offer, details });
    } catch {
      setNotice("Could not get an exact charge. Try requesting a new quote.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  async function confirm() {
    if (!quote || lock.current || disabled || ineligible(quote.offer)) return;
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
        body: JSON.stringify({
          quote_id: quote.details.quote_id,
          ...(quote.details.paymentMode ? {payment_mode: quote.details.paymentMode} : {}),
          ...(quote.details.teamRenewalAvailable && consentQuote === quote.details.quote_id ? {renew_team:true} : {}),
        }),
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

  return {
    credits, selected, team, flex, select, disabled, dollars,
    request: (offer: UsdOffer) => {
      void requestQuote(offer);
      document.getElementById("dashboard-checkout-quote")?.scrollIntoView({block:"nearest"});
    },
    review: <div id="dashboard-checkout-quote" className="space-y-3 text-xs text-zinc-300">
      {busy && <p role="status">Checking with the billing service…</p>}
      {quote && <section className="rounded-lg border border-zinc-800 bg-[#09090b] p-4 space-y-2" aria-label="Review checkout quote">
        <h3 className="font-semibold text-zinc-100">Review checkout quote</h3>
        <p>{quote.offer.plan_code === "team" ? "Team · 30 days" : "Flex · " + quote.offer.credits_per_purchase.toLocaleString() + " credits"}</p>
        <p>USD price: <strong>{dollars(quote.offer)}</strong></p>
        <p className="text-zinc-400">{quote.details.paymentMode === "test"
          ? "Paystack test mode. No real charge."
          : "Review the final amount on Paystack before paying."}</p>
        {quote.details.teamRenewalAvailable ? (
          <label className="flex items-start gap-2 rounded-lg border border-zinc-800 p-3">
            <input type="checkbox" className="mt-1" disabled={disabled}
              checked={consentQuote === quote.details.quote_id}
              onChange={e => setConsentQuote(e.target.checked ? quote.details.quote_id : null)} />
            <span>Automatically renew Team every 30 days using my verified reusable card.
              {" "}I authorize {dollars(quote.offer)} per renewal until cancelled.
              {" "}We recalculate the settlement amount each period.
              If either price changes, automatic renewal stops and I must confirm a new checkout.</span>
          </label>
        ) : quote.offer.plan_code === "team" && (
          <p className="text-zinc-400">This checkout does not enable automatic renewal.</p>
        )}
        <p className="text-zinc-400">
          Quote expires {new Date(quote.details.expires_at).toLocaleTimeString()}.
        </p>
        <div className="mt-4 grid gap-3">
          <button type="button" className="rounded-lg py-2 bg-indigo-600 text-white disabled:opacity-50" disabled={disabled || ineligible(quote.offer)}
            onClick={() => void confirm()}>Confirm and continue to Paystack</button>
          <button type="button" className="rounded-lg py-2 border border-zinc-800" disabled={busy}
            onClick={() => setQuote(null)}>Cancel</button>
        </div>
        <p className="text-zinc-400 mt-3">
          <a className="underline" href={FX_ATTRIBUTION} target="_blank" rel="noopener noreferrer">
            Rates by ExchangeRate-API
          </a>
        </p>
      </section>}
      {notice && <p role="status">{notice}</p>}
    </div>,
  };
}
