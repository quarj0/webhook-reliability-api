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
    if (!base) {
      setCapability({ state: "legacy" });
      return;
    }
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
  onReady?: (request: (plan: "flex" | "team") => void) => void;
};

export function UsdSandboxCheckout({ base, offers, activeTeam, flexCreditsRemain, blocked, checkoutReturnKey, onReady }: Props) {
  const [bundles, setBundles] = useState(1);
  const [quote, setQuote] = useState<{ offer: UsdOffer; details: UsdQuote } | null>(null);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [notice, setNotice] = useState("");
  const lock = useRef(false);
  const flex = offers.filter(offer => offer.plan_code === "flex");
  const dollars = (offer: UsdOffer) => formatMoney("USD", offer.list_amount_minor / 100);
  const requestQuoteRef = useRef<(offer: UsdOffer) => void>(() => {});
  const offersRef = useRef(offers);
  offersRef.current = offers;
  const bundlesRef = useRef(bundles);
  bundlesRef.current = bundles;
  useEffect(() => {
    onReady?.((plan) => {
      const currentOffers = offersRef.current;
      const offer = plan === "team"
        ? currentOffers.find(item => item.plan_code === "team")
        : currentOffers.find(item => item.plan_code === "flex" && item.flex_bundles === bundlesRef.current)
          ?? currentOffers.find(item => item.plan_code === "flex");
      if (offer) void requestQuoteRef.current(offer);
    });
  }, [onReady]);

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
      const details = response.ok ? parseUsdQuote(await response.json(), offer) : null;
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

  requestQuoteRef.current = requestQuote;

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
    <div aria-label="USD test checkout" className="space-y-3">
      {flex.length > 1 && <label className="block max-w-sm space-y-1.5 text-xs text-zinc-400">
        <span>Credits to buy</span>
        <select className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100"
          value={bundles} disabled={busy || unknown} onChange={event => {
            setBundles(Number(event.target.value));
            setQuote(null);
            setNotice("");
          }}>
          {flex.map(pack => <option key={pack.flex_bundles} value={pack.flex_bundles}>
            {dollars(pack)} · {pack.credits_per_purchase.toLocaleString("en-GB")} credits
          </option>)}
        </select>
      </label>}
      {quote && <section className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3" aria-label="Review checkout quote">
        <h3 className="text-sm font-semibold text-zinc-100">Review checkout quote</h3>
        <p className="text-zinc-200">USD price: <strong>{dollars(quote.offer)}</strong></p>
        <p className="text-zinc-200">Paystack charge: <strong>{formatMoney("GHS", quote.details.amount_minor / 100)}</strong></p>
        <p className="text-zinc-400">Paystack test mode. No real charge.</p>
        {quote.offer.plan_code === "team" && (
          <p className="text-zinc-400">This checkout does not enable automatic renewal.</p>
        )}
        {flexCreditsRemain && quote.offer.plan_code === "team" && !activeTeam && (
          <p className="text-zinc-400">Use remaining Flex credits first.</p>
        )}
        <p className="text-zinc-400">
          Quote expires {new Date(quote.details.expires_at).toLocaleTimeString()}.
        </p>
        <div className="grid gap-2">
          <button type="button" className="w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50"
            disabled={busy || blocked || unknown || (quote.offer.plan_code === "team" && flexCreditsRemain && !activeTeam)}
            onClick={() => void confirm()}>Confirm and continue to Paystack</button>
          <button type="button" className="w-full py-2 rounded-lg text-xs font-medium bg-zinc-900 border border-zinc-800 text-zinc-200 disabled:opacity-50"
            disabled={busy} onClick={() => setQuote(null)}>Cancel</button>
        </div>
        <p className="text-zinc-500">
          <a className="underline" href={FX_ATTRIBUTION} target="_blank" rel="noopener noreferrer">
            Rates by ExchangeRate-API
          </a>
        </p>
      </section>}
      {notice && <p role="status" className="text-zinc-300">{notice}</p>}
    </div>
  );
}
