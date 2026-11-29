import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const require = createRequire(import.meta.url);
const source = readFileSync(
  new URL("../../src/components/project-identifier.tsx", import.meta.url),
  "utf8",
);
const compiled = ts.transpileModule(source, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.CommonJS,
    jsx: ts.JsxEmit.ReactJSX,
    esModuleInterop: true,
  },
}).outputText;
const testModule = { exports: {} };
vm.runInNewContext(compiled, {
  exports: testModule.exports,
  module: testModule,
  require: (name) => name === "react-hot-toast"
    ? { __esModule: true, default: { success() {}, error() {} } }
    : require(name),
});
const { ProjectIdentifier } = testModule.exports;
const id = "ddc21845-d0f1-49af-8d35-2719dc641f69";

test("project ID is fully visible and copyable without revealing credentials", () => {
  const html = renderToStaticMarkup(
    React.createElement(ProjectIdentifier, { id, name: "QA project" }),
  );
  assert.match(html, /aria-label="Project ID"/);
  assert.match(html, /Project ID/);
  assert.match(html, new RegExp(id));
  assert.match(html, /select-all/);
  assert.match(html, /type="button"/);
  assert.match(html, /aria-label="Copy Project ID for QA project"/);
  assert.match(html, />Copy ID<\/button>/);
  assert.doesNotMatch(html, /whrctl_|whrk_|secret/i);
});

test("project picker and project overview both render the same identifier control", () => {
  const pages = [
    "../../src/app/dashboard/page.tsx",
    "../../src/app/dashboard/projects/[projectId]/page.tsx",
  ];
  for (const path of pages) {
    const code = readFileSync(new URL(path, import.meta.url), "utf8");
    assert.match(code, /import \{ ProjectIdentifier \}/);
    assert.match(code, /<ProjectIdentifier\s+id\s*=\s*\{\s*project\.id\s*\}/);
  }
});
