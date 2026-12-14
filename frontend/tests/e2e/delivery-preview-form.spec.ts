import { readFileSync } from "node:fs";
import { createElement, useState, type ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { jsx, jsxs, Fragment } from "react/jsx-runtime";
import vm from "node:vm";
import ts from "typescript";
import { expect, test } from "@playwright/test";

function load(path: string, dependencies: Record<string, unknown> = {}) {
  const source = readFileSync(new URL("../../src/" + path, import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    fileName: path,
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
      esModuleInterop: true,
    },
  });
  const module = { exports: {} };
  const React = { useState, useEffect() {}, useRef: (current: unknown) => ({ current }) };
  const modules: Record<string, unknown> = {
    react: React, "react/jsx-runtime": { jsx, jsxs, Fragment }, "react-hot-toast": {},
    ...dependencies,
  };
  vm.runInNewContext(outputText, { module, exports: module.exports, TextEncoder,
    require: (name: string) => {
      if (!Object.hasOwn(modules, name)) throw new Error("Unexpected server fixture import: " + name);
      return modules[name];
    },
  });
  return module.exports;
}

test("Enter in the delivery sample submits only the preview form @device-independent", async ({ page }) => {
  const projectId = "00000000-0000-4000-8000-000000000001";
  let confirmedCapability = false;
  const preview = load("components/delivery-payload-preview.tsx", {
    "@/lib/delivery-preview": load("lib/delivery-preview.ts"),
    "@/lib/bounded-backend-read": {},
    react: {
      useEffect() {},
      useRef: (current: unknown) => ({ current }),
      useState(initial: unknown) {
        // The first state in the preview component represents the server-confirmed project capability.
        if (!confirmedCapability) {
          confirmedCapability = true;
          return useState(projectId);
        }
        return useState(initial);
      },
    },
  });
  const { DeliveryContractForm } = load("components/delivery-contract-form.tsx", {
    "@/components/delivery-payload-preview": preview,
    "@/lib/bounded-backend-read": {},
    "@/lib/delivery-contract": load("lib/delivery-contract.ts"),
  }) as { DeliveryContractForm: ComponentType<{
    projectId: string;
    destinationId: string;
    initial: { payload_format: string; field_map: object; auth_mode: string; credential_configured: boolean };
  }> };
  await page.setContent(renderToStaticMarkup(createElement(DeliveryContractForm, {
    projectId, destinationId: projectId,
    initial: { payload_format: "raw", field_map: {}, auth_mode: "bearer", credential_configured: false },
  })));
  await page.evaluate(() => {
    document.body.dataset.submits = "";
    document.addEventListener("submit", (event) => {
      event.preventDefault();
      const button = (event as SubmitEvent).submitter;
      document.body.dataset.submits += `|${button?.textContent?.trim()}`;
    });
  });
  await page.getByLabel("Receiver credential").fill("synthetic-placeholder");
  await page.getByLabel("Sample event type").press("Enter");
  await expect(page.locator("body")).toHaveAttribute("data-submits", "|Preview JSON");
  await page.getByRole("button", { name: /Save delivery settings/ }).click();
  await expect(page.locator("body")).toHaveAttribute("data-submits", /\|Preview JSON\|Save delivery settings/);
});
