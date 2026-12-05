"use client";

import {
  CurrencyControls,
  CurrencySettlementNote,
  DisplayCurrencyProvider,
  DisplayPrice,
} from "./display-currency";
import { standardBillingOffers as offers } from "@/lib/standard-billing-offers";

export function PolicyOfferAmounts() {
  return (
    <DisplayCurrencyProvider>
      <div className="policy-offer-amounts">
        <CurrencyControls />
        <CurrencySettlementNote className="pricing-currency-note" />
        <ul aria-label="Standard revised offers">
          <li><strong>Free:</strong> {offers.free.eventUnits.toLocaleString("en-US")} event units per calendar month.</li>
          <li><strong>Team:</strong> <DisplayPrice amount={offers.team.amount} /> for {offers.team.eventUnits.toLocaleString("en-US")} event units per paid 30-day period.</li>
          <li><strong>Flex:</strong> <DisplayPrice amount={offers.flex.amount} /> for a bundle of {offers.flex.eventCredits.toLocaleString("en-US")} prepaid credits.</li>
        </ul>
      </div>
    </DisplayCurrencyProvider>
  );
}
