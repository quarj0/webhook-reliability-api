import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { expect, test } from "@playwright/test";

test("reference dashboard retains authenticated controls and confirms signed tests @device-independent", async () => {
  test.setTimeout(130_000);
  const { stdout } = await promisify(execFile)(process.execPath, ["tests/dashboard-reference/check.mjs"], {
    timeout: 120_000,
    maxBuffer: 1024 * 1024,
    env: { ...process.env, HOOKSTRIDE_DASHBOARD_HTTP_ONLY: "0" },
  });
  expect(stdout).toContain("Dashboard reference acceptance passed");
});
