import assert from "node:assert/strict";
import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";
const require = createRequire(realpathSync(fileURLToPath(import.meta.resolve("@cloudflare/vite-plugin"))));
const { Miniflare, convertV4MiniflareOptions } = require("miniflare");
function compile(path) { return ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText; }
const route = compile("../../src/app/api/display-currency/route.ts").replace('"next/server"', '"./response.js"').replace('"@/lib/display-currency"', '"./currency.js"');

test("real currency route bounds external data, refuses redirects and returns private fallback", async t => {
  const cases = [{ name: "valid" }, { name: "redirect", code: 302 }, { name: "bad-json", raw: "invalid" }, { name: "oversized", raw: "x".repeat(24577) }, { name: "stale", age: 74 * 3600 }, { name: "unavailable", code: 503 }];
  const calls = new Map();
  const runtime = new Miniflare(convertV4MiniflareOptions({ workers: cases.map(c => ({
    name: c.name, compatibilityDate: "2026-10-26", compatibilityFlags: ["nodejs_compat"],
    modules: [
      { type: "ESModule", path: "entry.js", contents: 'import { GET } from "./route.js"; export default { fetch: GET };' },
      { type: "ESModule", path: "route.js", contents: route },
      { type: "ESModule", path: "currency.js", contents: compile("../../src/lib/display-currency.ts") },
      { type: "ESModule", path: "response.js", contents: "export const NextResponse = Response;" },
    ],
    outboundService: request => {
      calls.set(c.name, (calls.get(c.name) || 0) + 1);
      assert.equal(request.url, "https://open.er-api.com/v6/latest/GHS");
      return new Response(c.raw || JSON.stringify({ result: "success", base_code: "GHS", time_last_update_unix: Math.floor(Date.now() / 1000) - (c.age || 0), rates: { GHS: 1, USD: 0.08, EUR: 0.07 } }), { status: c.code || 200, headers: c.code === 302 ? { Location: "https://untrusted.example" } : {} });
    },
  })) }));
  try {
    for (const c of cases) await t.test(c.name, async () => {
      const worker = await runtime.getWorker(c.name);
      const response = await worker.fetch("https://site.test/api/display-currency");
      assert.equal(response.status, 200);
      assert.equal(response.headers.get("Cache-Control"), "private, no-store");
      const data = await response.json();
      if (c.name === "valid") assert.equal(data.rates.USD, 0.08);
      else assert.equal(data.rates, null);
      assert.equal(calls.get(c.name), 1);
    });
  } finally { await runtime.dispose(); }
});
