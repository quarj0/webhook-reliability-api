import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
const require = createRequire(import.meta.url);
function load(path, overrides = {}) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText;
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require: name => overrides[name] || require(name), AbortController, setTimeout, clearTimeout });
  return m.exports;
}
const lib = load("../../src/lib/local-preview.ts");
const { LocalPreviewGuide } = load("../../src/components/local-preview-guide.tsx", { "@/lib/local-preview": lib });
const dev = "https://api-dev.hookstride.com";
const project = "00000000-0000-0000-0000-000000000001";
const source = { id: "00000000-0000-0000-0000-000000000002", name: "Preview source", provider: "custom", is_active: true };
test("local preview only uses confirmed development availability", async () => {
  assert.equal(await lib.checkLocalPreview("https://api.hookstride.com", () => { throw new Error("must not fetch"); }), false);
  assert.equal(await lib.checkLocalPreview(dev, async () => Response.json({ sessions: [] })), true);
  for (const response of [new Response(null, { status: 404 }), new Response(null, { status: 403 }), Response.json({ sessions: [null] }), Response.json({ sessions: {} })]) {
    assert.equal(await lib.checkLocalPreview(dev, async () => response), false);
  }
  let signal;
  assert.equal(await lib.checkLocalPreview(dev, s => {
    signal = s;
    return Promise.resolve({ status: 200, json: () => new Promise(() => {}) });
  }, 15), false);
  assert.equal(signal.aborted, true);
});
test("source-scoped commands reject paused, unknown and invalid sources", () => {
  assert.equal(lib.eligiblePreviewSource(source), true);
  assert.equal(lib.eligiblePreviewSource({...source,runtime:"go"}), true);
  assert.equal(lib.eligiblePreviewSource({...source,runtime:"go",provider:"shopify"}), true);
  for (const bad of [{ ...source, runtime: "unknown" }, { ...source, is_active: false }, { ...source, provider: "shopify" }, { ...source, id: "invalid; echo x" }]) {
    assert.equal(lib.eligiblePreviewSource(bad), false);
  }
  assert.equal(lib.previewCommand(project, source.id), "hookstride --env dev --project " + project + " listen 8000 --path /webhooks --source " + source.id);
  assert.equal(lib.previewCommand(project, "invalid; echo x"), null);
  const markup = renderToStaticMarkup(React.createElement(LocalPreviewGuide, { projectId: project, sources: [source, { ...source, id: project, runtime: "unknown", name: "Excluded source" }] }));
  assert.match(markup, /Preview source/);
  assert.doesNotMatch(markup, /Excluded source|Copy command/);
  assert.match(markup, /not the original provider signature/);
});
test("Local Development stays discoverable without exposing unavailable commands", () => {
  for (const [status, sources, message] of [
    ["ready", [], /Add an inbound source/],
    ["ready", [{...source, is_active:false}], /active source/],
    ["restricted", [source], /developer role/],
    ["unavailable", [source], /Check again/],
    ["checking", [source], /Checking local forwarding/],
  ]) {
    const html = renderToStaticMarkup(React.createElement(LocalPreviewGuide,
      {projectId:project, sources, status, retry:()=>{}}));
    assert.match(html, /Local Development/);
    assert.doesNotMatch(html, /<details|<summary/);
    assert.match(html, message);
    assert.doesNotMatch(html, /Copy command|Choose a source|hookstride --env/);
  }
});
