import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import React from "react";
import ts from "typescript";

const require = createRequire(import.meta.url);
const source = path => readFileSync(new URL("../../src/" + path, import.meta.url), "utf8");
function load(path, dependencies = {}, globals = {}) {
  const result = ts.transpileModule(source(path), {
    fileName: path, reportDiagnostics: true, compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
    },
  });
  assert.equal(result.diagnostics.length, 0);
  const mod = { exports: {} };
  vm.runInNewContext(result.outputText, {
    exports: mod.exports, module: mod, require: name => dependencies[name] ?? require(name), ...globals,
  });
  return mod.exports;
}
const { destinationReachabilityCapabilities } = load("lib/destination-reachability.ts");
test("production advertises advisory checks explicitly and retains legacy proof requirements", () => {
  for (const [input, available, required] of [
    [{ destination_reachability: true }, false, true],
    [{ destination_live_url_check: true, destination_reachability_required: false }, true, false],
    [{ destination_live_url_check: true, destination_reachability_required: false, destination_reachability: true }, true, false],
    [{ destination_live_url_check: false, destination_reachability_required: false, destination_reachability: true }, false, false],
    [{}, false, false],
  ]) {
    assert.equal(destinationReachabilityCapabilities(input).reachabilityAvailable, available);
    assert.equal(destinationReachabilityCapabilities(input).reachabilityRequired, required);
  }
});

function find(node, match) {
  if (Array.isArray(node)) return node.map(child => find(child, match)).find(Boolean);
  if (!React.isValidElement(node)) return undefined;
  return match(node) ? node : find(node.props.children, match);
}
const wait = () => new Promise(resolve => setImmediate(resolve));
const reply = (ok, data) => ({ ok, json: async () => data });
function harness(required, available = true) {
  const timers = new Map(), memory = [], effects = [], probes = [], creates = [], created = [];
  let cursor = 0, timerID = 0;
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
    useId() { return "receiver"; },
    useEffect(run, dependencies) {
      const pos = cursor++;
      const prev = memory[pos];
      if (!prev || dependencies.some((arg, index) => !Object.is(arg, prev.dependencies[index]))) {
        effects.push(() => {
          prev?.cleanup?.();
          memory[pos] = { dependencies, cleanup: run() };
        });
      }
    },
  };
  const icon = () => null;
  const { DestinationCreateForm } = load("components/destination-create-form.tsx", {
    react: hooks, "next/link": "a",
    "lucide-react": { CircleCheck: icon, CircleX: icon, Globe: icon, Terminal: icon },
    "react-hot-toast": { __esModule: true, default: { error() {} } },
  }, {
    URL, AbortController,
    window: {
      setTimeout(run) { timers.set(++timerID, run); return timerID; },
      clearTimeout(id) { timers.delete(id); },
    },
    fetch: async (url, options) => {
      if (url.endsWith("/reachability")) return new Promise(resolve => probes.push({ url, options, resolve }));
      creates.push({ url, options });
      return reply(true, {
        destination: { id: "24ec73a3-ce77-4912-b42c-73b504b13386" }, signing_secret: "synthetic-test-only",
      });
    },
  });
  function render() {
    cursor = 0;
    const tree = DestinationCreateForm({
      projectId: "fixture", reachabilityAvailable: available, reachabilityRequired: required,
      onCreated: (...args) => created.push(args),
    });
    for (const effect of effects.splice(0)) effect();
    return tree;
  }
  render();
  const input = (attribute, value) => find(render(), node => node.type === "input" && node.props[attribute] === value);
  input("placeholder", "Task update receiver").props.onChange({ target: { value: "Receiver" } });
  return {
    probes, creates, created, render,
    url(value) {
      input("type", "url").props.onChange({ target: { value } });
      render();
    },
    runTimer() {
      for (const [id, run] of timers) { timers.delete(id); void run(); }
    },
    disabled: () => find(render(), node => node.type === "button" && node.props.type === "submit").props.disabled,
    notice: () => find(render(), node => node.props.role === "status")?.props.children,
    retry: () => find(render(), node => node.props["aria-label"] === "Retry reachability check").props.onClick(),
    submit: () => find(render(), node => node.type === "form" && typeof node.props.onSubmit === "function")
      .props.onSubmit({ preventDefault() {} }),
  };
}

test("a live advisory check shows progress and failure but never blocks a valid Save", async () => {
  const form = harness(false);
  form.url("https://receiver.example.test/webhook");
  assert.equal(form.notice(), "Checking URL…");
  assert.equal(form.disabled(), false);
  form.runTimer();
  assert.equal(form.probes.length, 1);
  form.probes[0].resolve(reply(false, { detail: "Destination check is unavailable." }));
  await wait();
  assert.match(form.notice(), /Destination check is unavailable.*You can still save/);
  assert.equal(form.disabled(), false);
  await form.submit();
  assert.equal(form.created.length, 1);
  assert.equal(JSON.parse(form.creates[0].options.body).url, "https://receiver.example.test/webhook");
});

test("a required check blocks Save, ignores stale success, and unlocks after Retry succeeds", async () => {
  const form = harness(true);
  form.url("https://first.example.test/hook");
  form.runTimer();
  assert.equal(form.disabled(), true);
  form.url("https://second.example.test/hook");
  form.runTimer();
  assert.equal(form.probes[0].options.signal.aborted, true);
  form.probes[0].resolve(reply(true, { reachable: true }));
  form.probes[1].resolve(reply(true, { reachable: false }));
  await wait();
  assert.equal(form.notice(), "Hookstride could not reach this receiver.");
  assert.equal(form.disabled(), true);
  await form.submit();
  assert.equal(form.creates.length, 0);
  form.retry();
  form.render();
  form.runTimer();
  assert.equal(form.notice(), "Checking URL…");
  form.probes[2].resolve(reply(true, { reachable: true }));
  await wait();
  assert.equal(form.notice(), "Hookstride reached this URL.");
  assert.equal(form.disabled(), false);
  await form.submit();
  assert.equal(JSON.parse(form.creates[0].options.body).url, "https://second.example.test/hook");
});

test("no live-check capability shows no notice and leaves a valid Save available", async () => {
  const form = harness(false, false);
  form.url("not-a-url");
  await form.submit();
  assert.equal(form.creates.length, 0);
  form.url("https://receiver.example.test/webhook");
  assert.equal(form.notice(), undefined);
  assert.equal(form.disabled(), false);
  form.runTimer();
  assert.equal(form.probes.length, 0);
  await form.submit();
  assert.equal(form.created.length, 1);
});

test("Save can proceed while an advisory check is still in flight", async () => {
  const form = harness(false);
  form.url("https://receiver.example.test/webhook");
  form.runTimer();
  assert.equal(form.probes.length, 1);
  await form.submit();
  form.render();
  assert.equal(form.probes[0].options.signal.aborted, true);
  form.probes[0].resolve(reply(true, { reachable: true }));
  await wait();
  assert.equal(form.notice(), undefined);
  assert.equal(form.created.length, 1);
});
