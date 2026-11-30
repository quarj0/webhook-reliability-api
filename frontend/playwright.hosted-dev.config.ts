import { defineConfig } from "@playwright/test";
import { statSync } from "node:fs";

const origin = process.env.HOOKSTRIDE_HOSTED_DEV_ORIGIN;
const storageState = process.env.HOOKSTRIDE_HOSTED_DEV_SESSION;
if (process.env.HOOKSTRIDE_HOSTED_DEV_TEST !== "1" ||
    origin !== "https://hookstride-dev.quarjoba.workers.dev" ||
    !storageState) {
  throw new Error("Explicit hosted dev opt-in, exact dev origin and synthetic session required.");
}
const stat = statSync(storageState);
if (!stat.isFile() || (stat.mode & 0o077) !== 0) {
  throw new Error("Use a private synthetic session file (mode 0600).");
}
export default defineConfig({
  testDir: "./tests/hosted",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180_000,
  reporter: "line",
  use: {
    baseURL: origin,
    storageState,
    browserName: "chromium",
    trace: "off",
    screenshot: "off",
    video: "off",
    serviceWorkers: "block",
  },
});
