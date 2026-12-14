import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";
const source = readFileSync(new URL("../../src/lib/display-currency.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const currency = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const { parseDisplayRates, displayPrice, validCurrencyChoice, DEFAULT_DISPLAY_CURRENCY, SETTLEMENT_CURRENCY } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const now = Date.now();
const feed = { result: "success", base_code: "GHS", time_last_update_unix: Math.floor(now / 1000), rates: { GHS: 1, USD: 0.08, EUR: 0.07 } };

test("USD is the default display currency, GHS is settlement and location is never used", () => {
  assert.equal(DEFAULT_DISPLAY_CURRENCY, "USD");
  assert.equal(SETTLEMENT_CURRENCY, "GHS");
  assert.equal(currency.currencyForCountry, undefined);
  for (const code of ["GHS", "USD", "EUR"]) assert.equal(validCurrencyChoice(code), true);
  // A preference saved by the retired "automatic" option must not be restored.
  for (const stale of ["auto", "gbp", "", null, undefined, 7]) assert.equal(validCurrencyChoice(stale), false);
});
test("dated estimates preserve settlement and never invent rates", () => {
  const rates = parseDisplayRates(feed, now);
  assert.deepEqual(displayPrice(99, "GHS", "USD", rates), { amount: 7.92, currency: "USD", estimated: true });
  assert.deepEqual(displayPrice(99, "GHS", "GHS", rates), { amount: 99, currency: "GHS", estimated: false });
  assert.deepEqual(displayPrice(99, "GHS", "USD", null), { amount: 99, currency: "GHS", estimated: false });
  assert.deepEqual(displayPrice(99, "EUR", "USD", rates), { amount: 99, currency: "EUR", estimated: false });
  assert.equal(displayPrice(0, "GHS", "EUR", null).amount, 0);
  for (const invalid of [{ ...feed, base_code: "USD" }, { ...feed, time_last_update_unix: (now - 73 * 3600_000) / 1000 }, { ...feed, time_last_update_unix: (now + 2 * 3600_000) / 1000 }, { ...feed, rates: { GHS: 1, USD: Infinity, EUR: 0.07 } }, { ...feed, rates: { GHS: 1, USD: 0 } }]) assert.equal(parseDisplayRates(invalid, now), null);
});

test("payment history follows the selected currency without changing the recorded charge", () => {
  const rates = parseDisplayRates(feed, now);
  const record = Object.freeze({ currency: "GHS", amount_minor: 9900 });
  const show = (selected, conversion = rates) =>
    currency.paymentHistoryDisplay(record.amount_minor, record.currency, selected, conversion);
  assert.deepEqual(show("USD"), { label: "≈ USD 7.92", estimated: true });
  assert.deepEqual(show("EUR"), { label: "≈ EUR 6.93", estimated: true });
  assert.deepEqual(show("GHS"), { label: "GHS 99.00", estimated: false });
  assert.deepEqual(show("EUR", null), show("GHS"));
  assert.equal(record.amount_minor, 9900);
  assert.equal(record.currency, "GHS");
  assert.deepEqual(currency.paymentHistoryDisplay(9900, "EUR", "USD", rates), {
    label: "EUR 99.00", estimated: false,
  });
  assert.deepEqual(currency.paymentHistoryDisplay(0, "GHS", "EUR", rates), {
    label: "GHS 0.00", estimated: false,
  });
});
