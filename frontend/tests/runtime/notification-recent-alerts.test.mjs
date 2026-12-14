import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/notification-activity.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const loaded = { exports: {} };
vm.runInNewContext(compiled, { exports: loaded.exports, module: loaded });
const { parseRecentAlerts } = loaded.exports;
const row = {
  id: "ec0b283e-fda7-40c0-8883-be612f391bbc", type: "delivery_failed", channel: "slack", status: "sent",
  created_at: "2026-12-05T12:31:45.000001Z", sent_at: "2026-12-05T12:32:50.000001Z",
};
const older = { ...row, id: "2468892a-9d34-4f88-b7f0-097a22c4c011", channel: null, status: "suppressed", created_at: "2026-12-05T12:29:00Z", sent_at: null };

test("recent rows preserve backend ordering and never project raw body or credentials", () => {
  const rows = parseRecentAlerts({ rows: [{ ...row, extra_body: "not returned" }, older] });
  assert.equal(rows.map(item => item.id).join(","), row.id + "," + older.id);
  assert.equal(rows[0].channel, "slack");
  assert.equal(rows[1].channel, null);
  assert.equal(Object.hasOwn(rows[0], "extra_body"), false);
  assert.equal(parseRecentAlerts({ rows: [] }).length, 0);
});
test("malformed, unsorted, oversized and duplicate activity snapshots fail closed", () => {
  for (const value of [
    { rows: [row, row] }, { rows: [older, row] }, { rows: Array(21).fill(row) },
    { rows: [{ ...row, status: "unknown" }] }, { rows: [{ ...row, channel: "unknown" }] },
    { rows: [{ ...row, id: "bad" }] }, { rows: [{ ...row, sent_at: "today" }] },
    { rows: [{ ...row, created_at: null }] },
  ]) assert.equal(parseRecentAlerts(value), null);
});
