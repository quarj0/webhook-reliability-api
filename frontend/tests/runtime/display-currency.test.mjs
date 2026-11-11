import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";
const source = readFileSync(new URL("../../src/lib/display-currency.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { currencyForCountry, parseDisplayRates, displayPrice } = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));
const now = Date.now();
const feed = { result: "success", base_code: "GHS", time_last_update_unix: Math.floor(now / 1000), rates: { GHS: 1, USD: 0.08, EUR: 0.07 } };

test("Ghana uses GHS, euro area EUR, others USD with no charge decisions", () => {
  for (const [country, currency] of [["GH", "GHS"], ["de", "EUR"], ["BG", "EUR"], ["GB", "USD"], ["CH", "USD"], ["US", "USD"], [null, "USD"]]) assert.equal(currencyForCountry(country), currency);
});
test("dated estimates preserve settlement and never invent rates", () => {
  const rates = parseDisplayRates(feed, now);
  assert.equal(displayPrice(99, "GHS", "USD", rates).amount, 7.92);
  assert.deepEqual(displayPrice(99, "GHS", "USD", null), { amount: 99, currency: "GHS", estimated: false });
  assert.deepEqual(displayPrice(99, "EUR", "USD", rates), { amount: 99, currency: "EUR", estimated: false });
  assert.equal(displayPrice(0, "GHS", "EUR", null).amount, 0);
  for (const invalid of [{ ...feed, base_code: "USD" }, { ...feed, time_last_update_unix: (now - 73 * 3600_000) / 1000 }, { ...feed, time_last_update_unix: (now + 2 * 3600_000) / 1000 }, { ...feed, rates: { GHS: 1, USD: Infinity, EUR: 0.07 } }, { ...feed, rates: { GHS: 1, USD: 0 } }]) assert.equal(parseDisplayRates(invalid, now), null);
});
