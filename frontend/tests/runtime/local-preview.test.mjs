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
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require: name => overrides[name] || require(name), AbortController, AbortSignal, setTimeout, clearTimeout });
  return m.exports;
}
const lib = load("../../src/lib/local-preview.ts");
const { LocalPreviewGuide } = load("../../src/components/local-preview-guide.tsx", { "@/lib/local-preview": lib });
const dev = "https://api-dev.hookstride.com";
const project = "00000000-0000-0000-0000-000000000001";
const source = { id: "00000000-0000-0000-0000-000000000002", name: "Preview source", provider: "custom", is_active: true };
test("local preview binds the command to the confirmed API environment", async () => {
  const prod = "https://api.hookstride.com";
  assert.equal(lib.previewEnvironment(prod,dev),null);
  assert.equal(lib.previewEnvironment(dev,prod),null);
  assert.equal(lib.previewEnvironment(prod,prod),"production");
  assert.equal((await lib.checkLocalPreview(prod, async () => Response.json({sessions:[]}))).status,200);
  assert.equal((await lib.checkLocalPreview("https://unknown.invalid", () => { throw new Error("must not fetch"); })).status,403);
  const slow = await lib.checkLocalPreview(dev, async () => {
    await new Promise(resolve=>setTimeout(resolve,2000));
    return Response.json({sessions:[]});
  });
  assert.equal(slow.result.available,true);
  for (const [response, status] of [[new Response(null,{status:404}),404],[new Response(null,{status:401}),401],[new Response(null,{status:403}),403],
    [Response.json({sessions:[null]}),502],[Response.json({sessions:{}}),502],[Response.json({sessions:[]} ,{status:503}),503]]) {
    const check=await lib.checkLocalPreview(dev,async()=>response);
    assert.equal(check.status,status);
    assert.equal(check.result.available,false);
  }
  const rate=await lib.checkLocalPreview(dev,async()=>new Response(null,{status:429,headers:{"Retry-After":"2"}}));
  assert.equal(rate.status,429);
  assert.equal(rate.retryAfter,"2");
  let signal;
  const timeout=await lib.checkLocalPreview(dev,s=>{
    signal=s;
    return Promise.resolve({status:200,json:()=>new Promise(()=>{})});
  },15);
  assert.equal(timeout.status,503);
  assert.equal(timeout.result.available,false);
  assert.equal(signal.aborted,true);
});
test("local verification retries only transient failures and respects budget and cancellation",async()=>{
  const ctl=new AbortController();
  let attempts=0;
  const recovered=await lib.verifyLocalPreview(async()=>{
    if (++attempts===1) return new Response(null,{status:503});
    return Response.json({available:true});
  },ctl.signal);
  assert.equal(recovered.available,true);
  assert.equal(attempts,2);
  attempts=0;
  const start=Date.now();
  assert.equal((await lib.verifyLocalPreview(async()=>{
    if (++attempts===1) return new Response(null,{status:429,headers:{"Retry-After":"1"}});
    assert.ok(Date.now()-start>=950);
    return Response.json({available:true});
  },ctl.signal,2000)).available,true);
  assert.equal(attempts,2);
  const now=Date.UTC(2026,11,29,18,12,0);
  assert.equal(lib.retryDelay("0",now),0);
  assert.equal(lib.retryDelay("2",now),2000);
  assert.equal(lib.retryDelay("Tue, 29 Dec 2026 18:12:02 GMT",now),2000);
  const malformed=["1.5","0.5","-1","1e3","9999999999999999999999999","2026-12-29","Tue, 29 Feb 2026 18:12:00 GMT","Mon, 29 Dec 2026 18:12:02 GMT","Tue, 29 Dec 2026 24:12:02 GMT","Tue, 29 Dec 2026 18:12:02 UTC"];
  for(const value of malformed)assert.equal(lib.retryDelay(value,now),null,value);
  for (const [status,retryAfter] of [[401,null],[403,null],[404,null],[502,null],[429,null],[429,"60"],...malformed.map(value=>[429,value])]) {
    attempts=0;
    const denied=await lib.verifyLocalPreview(async()=>{
      ++attempts;
      return new Response(null,{status,headers:retryAfter?{"Retry-After":retryAfter}:{}});
    },ctl.signal,1000);
    assert.equal(denied.available,false);
    assert.equal(attempts,1);
  }
  for(const body of [[],null,true,"true",{available:"true"},{available:1}]){
    const rejected=await lib.verifyLocalPreview(async()=>Response.json(body),ctl.signal);
    assert.equal(rejected.available,false);
  }
  attempts=0;
  const stopped=new AbortController();
  const pending=lib.verifyLocalPreview(async()=>{ attempts++; stopped.abort(); return new Response(null,{status:503}); },stopped.signal);
  assert.equal((await pending).available,false);
  assert.equal(attempts,1);
  const old=new AbortController();
  const late=lib.verifyLocalPreview(async()=>{old.abort();return Response.json({available:true});},old.signal);
  assert.equal((await late).available,false);
});
test("source-scoped commands reject paused, unknown and invalid sources", () => {
  assert.equal(lib.eligiblePreviewSource(source), true);
  assert.equal(lib.eligiblePreviewSource({...source,runtime:"go"}), true);
  assert.equal(lib.eligiblePreviewSource({...source,runtime:"go",provider:"shopify"}), true);
  for (const bad of [{ ...source, runtime: "unknown" }, { ...source, is_active: false }, { ...source, provider: "shopify" }, { ...source, id: "invalid; echo x" }]) {
    assert.equal(lib.eligiblePreviewSource(bad), false);
  }
  assert.equal(lib.previewCommand(project, source.id), "hookstride --env dev --project " + project + " listen 8000 --path /webhooks --source " + source.id);
  assert.equal(lib.previewCommand(project, source.id, "production"), "hookstride --env production --project " + project + " listen 8000 --path /webhooks --source " + source.id);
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
