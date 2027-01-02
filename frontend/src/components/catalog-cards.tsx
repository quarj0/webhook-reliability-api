"use client";

import { DisplayCurrencyProvider, useDisplayCurrency } from "./display-currency";
import { usdLabel } from "@/lib/display-currency";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import { parsePublicBillingCatalog, requestsDevUsdList, type PublicBillingCatalog } from "@/lib/public-billing-catalog";

const Preview = dynamic(() => import("./public-pricing-redesign"));

export function CatalogCards({ full = false }: { full?: boolean }) {
  return <DisplayCurrencyProvider requireRates><Offers full={full} /></DisplayCurrencyProvider>;
}

function Offers({ full }: { full: boolean }) {
  const { rates, loaded } = useDisplayCurrency();
  const [sandbox, setSandbox] = useState(false);
  const [catalog, setCatalog] = useState<PublicBillingCatalog | null>();
  const [revision, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/public-billing-catalog", { cache: "no-store", redirect: "error", signal: controller.signal })
      .then(async response => response.status === 200 ? await response.json() : null)
      .catch(() => null)
      .then(result => { if (!controller.signal.aborted) {
        setSandbox(requestsDevUsdList(result));
        setCatalog(parsePublicBillingCatalog(result));
      } });
    return () => controller.abort();
  }, [revision]);
  if (catalog === undefined) return <p role="status">Loading current prices…</p>;
  if (!catalog) return <p role="alert">Current prices are unavailable. <button className="underline" onClick={() => { setCatalog(undefined); retry(v => v + 1); }}>Try again</button> · <Link className="underline" href="/billing-policy">Billing policies</Link></p>;

  const { free, flex, team, currency } = catalog;
  const number = (n: number) => n.toLocaleString("en-US");
  const money = (minor: number) => minor && !loaded ? "Loading USD…" : usdLabel(minor / 100, currency, rates);
  const offers = [
    ["Free", money(0), number(free.monthly_event_quota) + " events per month"],
    ["Flex", money(flex.amount_minor), number(flex.credits_per_purchase) + " credits per purchase"],
    ["Team", money(team.amount_minor), number(team.monthly_event_quota) + " events per " + team.period_days + " days"],
  ];
  return <div id="plan-comparison" className="space-y-6">
    <div className="grid gap-4 md:grid-cols-3">
      {offers.map(([name, price, allowance]) => (
        <article key={name} className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-6">
          <h2 className="font-semibold">{name}</h2>
          <p className="my-3 font-mono text-2xl font-bold">{price}</p>
          <p className="text-sm text-emerald-400">{allowance}</p>
        </article>
      ))}
    </div>
    <p className="text-sm text-zinc-400">Approximate USD prices use <a className="underline" href="https://www.exchangerate-api.com">ExchangeRate-API</a>. Paystack shows the final amount before payment. Already funded deliveries continue when credits run out. New requests can be rejected. <Link className="underline" href="/billing-policy">Billing policies</Link></p>
    <Link className="inline-block rounded-lg bg-orange-400 px-5 py-3 font-semibold text-black" href="/dashboard?mode=production&section=billing">View workspace billing →</Link>
    {sandbox && (full ? <Preview /> : <nav className="flex flex-wrap gap-4">
      <Link href="/pricing#flex-packs">Preview Flex packs</Link>
      <Link href="/pricing#team-calculator">Preview Team</Link>
      <Link href="/pricing#custom-configurator">Preview Custom</Link>
    </nav>)}
  </div>;
}
