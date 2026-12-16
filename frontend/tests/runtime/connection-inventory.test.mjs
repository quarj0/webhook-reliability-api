import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { test } from "node:test";

const source = stripTypeScriptTypes(readFileSync(new URL("../../src/lib/connection-inventory.ts", import.meta.url), "utf8"));
const { connectionInventory, inventoryWebhookUrl } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

const id = "00000000-0000-0000-0000-000000000001";
const sourceRow = { id, name: "Stripe", provider: "stripe", routing: "rules", is_active: true };
const destination = { id: "dest", name: "Billing receiver", is_active: true };
const route = { id: "r", source: id, endpoint: destination.id, is_active: true };

test("groups rules by pair without promoting inactive or unlisted destinations", () => {
  const rows = connectionInventory([sourceRow], [destination], [route, { ...route, id: "r2", is_active: false }], []);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].routes.length, 2);
  assert.equal(rows[0].status, "Active");
  assert.equal(connectionInventory([sourceRow], [], [route], [])[0].status, "Status unavailable");
  const pausedDestination = connectionInventory([sourceRow], [{ ...destination, is_active: false }], [route], [])[0];
  assert.equal(pausedDestination.status, "Paused");
  assert.deepEqual(pausedDestination.statusReasons, ["Destination paused"]);
  assert.deepEqual(connectionInventory([sourceRow], [destination], [{ ...route, is_active: false }], [])[0].statusReasons, ["All routing rules paused"]);
  assert.equal(connectionInventory([sourceRow], [destination], [{ ...route, is_active: false }], [])[0].status, "Paused");
});

test("reference sources report bindings, not unrelated rule rows", () => {
  const binding = { id: "b", source: id, endpoint: destination.id };
  const rows = connectionInventory([{ ...sourceRow, routing: "reference", is_active: false }], [destination], [route], [binding]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].bindingCount, 1);
  assert.equal(rows[0].routes.length, 0);
  assert.equal(rows[0].status, "Paused");
});

test("only Go-managed sources receive canonical v2 URLs", () => {
  assert.equal(inventoryWebhookUrl(sourceRow), null);
  const goSource = { ...sourceRow, runtime: "go", ingest_origin: "https://go.example.test/go" };
  assert.equal(inventoryWebhookUrl(goSource), "https://go.example.test/ingest/v2/" + id + "/");
  assert.equal(inventoryWebhookUrl({ ...goSource, ingest_origin: "https://go.example.test/" }),
    "https://go.example.test/ingest/v2/" + id + "/");
  assert.equal(inventoryWebhookUrl({ ...goSource, ingest_origin: "http://go.example.test" }), null);
  assert.equal(inventoryWebhookUrl({ ...goSource, ingest_origin: "https://go.example.test/go?unexpected=1" }), null);
  assert.equal(inventoryWebhookUrl({ ...goSource, id: "../key" }), null);
  assert.equal(inventoryWebhookUrl({ ...sourceRow, provider: "shopify" }), null);
  assert.equal(inventoryWebhookUrl({ ...goSource, runtime: undefined }), null);
});
