import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/alert-issue.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const mod = { exports: {} };
vm.runInNewContext(compiled, { exports: mod.exports, module: mod });
const { alertIssueId, parseAlertIssue, parseIssueAction, issueActionConfirmed, alertMuteId, parseMutedAlertPage } = mod.exports;

const id = "4d056b03-c649-4e23-97ea-8fccfd60b658";
const event = "49f09150-50ac-456d-a8b2-d5a0878f0677";
const destination = "b1077146-8ced-43ee-a574-7576e0103a30";
const snapshot = {
  notification_id: id, event_id: event, destination_id: destination,
  http_status: 503, state: "active", snoozed_until: null,
};

test("action links accept one UUID and snapshots must be bound to that notification", () => {
  assert.equal(alertIssueId(id.toUpperCase()), id);
  for (const bad of [undefined, null, "x", [id, id], id + "?a=b", "/" + id]) {
    assert.equal(alertIssueId(bad), null);
  }
  assert.equal(parseAlertIssue(snapshot, id)?.notification_id, id);
  assert.equal(parseAlertIssue(snapshot, event), null);
  for (const bad of [
    { ...snapshot, state: "unknown" },
    { ...snapshot, state: "ignored", snoozed_until: "2026-12-03T10:00:00Z" },
    { ...snapshot, state: "snoozed", snoozed_until: null },
    { ...snapshot, state: "snoozed", snoozed_until: "2026-12-03" },
    { ...snapshot, http_status: "503" },
    { ...snapshot, http_status: 200 },
    { ...snapshot, http_status: 600 },
    { ...snapshot, destination_id: "../../other" },
  ]) assert.equal(parseAlertIssue(bad, id), null);
  assert.ok(parseAlertIssue({ ...snapshot, state: "snoozed", snoozed_until: "2026-12-03T10:00:00.123456+00:00" }, id));
  assert.deepEqual(
    Object.keys(parseAlertIssue({ ...snapshot, unexpected: "not serialized" }, id)).sort(),
    Object.keys(snapshot).sort(),
  );
});

test("only explicit action bodies are accepted; a mismatched state cannot confirm a change", () => {
  for (const action of ["ignore", "snooze_1h", "snooze_24h", "unmute"]) {
    assert.equal(parseIssueAction({ action }), action);
  }
  for (const bad of [null, {}, { action: true }, { action: "delete" }, { action: "ignore", state: "ignored" }]) {
    assert.equal(parseIssueAction(bad), null);
  }
  assert.equal(issueActionConfirmed(snapshot, "ignore"), false);
  assert.equal(issueActionConfirmed({ ...snapshot, state: "ignored" }, "ignore"), true);
  assert.equal(issueActionConfirmed({ ...snapshot, state: "snoozed" }, "snooze_24h"), true);
  assert.equal(issueActionConfirmed(snapshot, "unmute"), true);
});

test("muted rows have valid scoped fingerprints and descending, advancing cursors", () => {
  const ignored = {
    id: 9, destination_id: destination, destination_name: "Webhook receiver",
    http_status: 503, state: "ignored", snoozed_until: null,
  };
  const snoozed = { ...ignored, id: 7, state: "snoozed", snoozed_until: "2026-12-03T10:00:00Z" };
  assert.equal(alertMuteId("9"), 9);
  for (const bad of ["09", "1.0", -1, 0, true, "9007199254740992"]) assert.equal(alertMuteId(bad), null);
  assert.equal(parseMutedAlertPage({ results: [ignored, snoozed], next_before: 7 })?.next_before, 7);
  assert.equal(parseMutedAlertPage({ results: [], next_before: null }, 7)?.results.length, 0);
  for (const bad of [
    { results: [snoozed, ignored], next_before: null },
    { results: [ignored, ignored], next_before: null },
    { results: [ignored], next_before: 10 },
    { results: [], next_before: 10 },
    { results: [{ ...ignored, destination_name: "" }], next_before: null },
    { results: [{ ...snoozed, snoozed_until: "yesterday" }], next_before: null },
  ]) assert.equal(parseMutedAlertPage(bad), null);
  assert.equal(parseMutedAlertPage({ results: [ignored], next_before: null }, 9), null);
});
