import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import React from "react";
import ts from "typescript";

const require = createRequire(import.meta.url);
const src = name => readFileSync(new URL("../../src/" + name, import.meta.url), "utf8");
function load(name, dependencies = {}, scope = {}) {
  const compiled = ts.transpileModule(src(name), {
    fileName: name, reportDiagnostics: true,
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  });
  assert.equal(compiled.diagnostics.length, 0);
  const mod = { exports: {} };
  vm.runInNewContext(compiled.outputText, {
    exports: mod.exports,
    module: mod,
    require: name => dependencies[name] ?? require(name),
    ...scope,
  });
  return mod.exports;
}
const parser = load("lib/destination-auto-replay.ts");
const id = "4d056b03-c649-4e23-97ea-8fccfd60b658";
const project = "c8b2295e-6be2-4ae3-8a45-c076258defe7";
const saved = { id, auto_replay_available: true, auto_replay_enabled: false };

test("automatic replay requires explicit capability, scoped ID and single-field writes", () => {
  assert.equal(parser.parseDestinationAutoReplay(saved, id)?.auto_replay_enabled, false);
  assert.equal(parser.parseDestinationAutoReplay({ ...saved, auto_replay_available: false }, id)?.auto_replay_available, false);
  for (const bad of [null, { id }, { ...saved, id: project }, { ...saved, auto_replay_available: null },
    { ...saved, auto_replay_enabled: "false" }]) assert.equal(parser.parseDestinationAutoReplay(bad, id), null);
  assert.equal(Object.hasOwn(parser.parseDestinationAutoReplay({ ...saved, signing_secret: "never-copy" }, id), "signing_secret"), false);
  assert.equal(parser.parseAutoReplayPatch({ auto_replay_enabled: false })?.auto_replay_enabled, false);
  for (const bad of [null, {}, { auto_replay_enabled: 1 }, { auto_replay_enabled: true, payload_format: "mapped" }])
    assert.equal(parser.parseAutoReplayPatch(bad), null);
});

function find(node, match) {
  if (!node) return undefined;
  if (Array.isArray(node)) return node.map(child => find(child, match)).find(Boolean);
  if (!React.isValidElement(node)) return undefined;
  return match(node) ? node : find(node.props.children, match);
}
function controls(initial, responses) {
  const memory = [], calls = [];
  let cursor = 0;
  const hooks = {
    useState(initial) {
      const pos = cursor++;
      if (!(pos in memory)) memory[pos] = initial;
      return [memory[pos], value => { memory[pos] = typeof value === "function" ? value(memory[pos]) : value; }];
    },
    useRef(initial) {
      const pos = cursor++;
      if (!(pos in memory)) memory[pos] = { current: initial };
      return memory[pos];
    },
  };
  const { DestinationAutoReplaySettings } = load("components/destination-auto-replay-settings.tsx", {
    react: hooks, "@/lib/destination-auto-replay": parser,
    "@/lib/bounded-backend-read": { boundedBackendRead: async send => send(undefined) },
  }, { fetch: (url, options) => {
    calls.push({ url, method: options.method, body: options.body });
    assert.ok(responses.length);
    return responses.shift();
  } });
  return {
    render() {
      cursor = 0;
      return DestinationAutoReplaySettings({ projectId: project, destinationId: id, initial });
    },
    calls,
  };
}
const switchIn = tree => find(tree, node => node.props.role === "switch");
const buttonIn = (tree, label) => find(tree, node => node.type === "button" && node.props.children === label);
const flush = () => new Promise(resolve => setImmediate(resolve));

test("the switch stays on its confirmed value until a single isolated update succeeds", async () => {
  let resolve;
  const run = controls(saved, [new Promise(complete => { resolve = complete; })]);
  switchIn(run.render()).props.onClick();
  assert.equal(switchIn(run.render()).props["aria-checked"], false);
  assert.equal(switchIn(run.render()).props.disabled, true);
  assert.deepEqual(run.calls, [{
    url: "/api/projects/" + project + "/destinations/" + id + "/auto-replay", method: "PATCH",
    body: '{"auto_replay_enabled":true}',
  }]);
  resolve({ ok: true, data: { ...saved, auto_replay_enabled: true } });
  await flush();
  assert.equal(switchIn(run.render()).props["aria-checked"], true);
});

test("rejected writes require reconciliation, and a suspended runtime never offers enable", async () => {
  const run = controls(saved, [{ ok: false, data: null }, { ok: true, data: { ...saved, auto_replay_available: false } }]);
  switchIn(run.render()).props.onClick();
  await flush();
  assert.equal(switchIn(run.render()), undefined);
  buttonIn(run.render(), "Refresh preference").props.onClick();
  await flush();
  assert.equal(run.calls[1].method, undefined);
  assert.equal(switchIn(run.render()), undefined);
  assert.equal(buttonIn(run.render(), "Turn off saved preference"), undefined);
  const dormant = controls({ ...saved, auto_replay_available: false, auto_replay_enabled: true },
    [{ ok: true, data: { ...saved, auto_replay_available: false } }]);
  assert.equal(switchIn(dormant.render()), undefined);
  buttonIn(dormant.render(), "Turn off saved preference").props.onClick();
  await flush();
  assert.equal(dormant.calls[0].body, '{"auto_replay_enabled":false}');
  assert.equal(buttonIn(dormant.render(), "Turn off saved preference"), undefined);
});
