import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";

const frontend = resolve(import.meta.dirname, "../..");
const packageFile = JSON.parse(
  readFileSync(resolve(frontend, "package.json"), "utf8"),
) as { scripts: Record<string, string> };
const cloudflareSource = readFileSync(
  resolve(frontend, "cloudflare.config.ts"), "utf8",
);

test("dev deploy selects the dev Vite mode and the isolated Worker", () => {
  expect(packageFile.scripts["deploy:dev:vinext"]).toContain(
    "HOOKSTRIDE_CF_ENV=dev",
  );
  expect(packageFile.scripts["deploy:dev:vinext"]).toContain(
    "HOOKSTRIDE_CF_WORKER_NAME=hookstride-dev",
  );
  expect(packageFile.scripts["deploy:dev:vinext"]).toContain("--env dev");
  expect(cloudflareSource).toContain('mode !== "dev"');
  expect(cloudflareSource).toContain(
    "GOOGLE_OAUTH_CLIENT_ID:",
  );
  expect(cloudflareSource).toContain(
    'deploymentEnvironment === "production" ? bindings.secret() : undefined',
  );
});

test("production deploy retains its own protected Google bindings", () => {
  expect(packageFile.scripts["deploy:prod:vinext"]).toContain(
    "HOOKSTRIDE_CF_ENV=production",
  );
  expect(packageFile.scripts["deploy:prod:vinext"]).not.toContain("--env dev");
  expect(cloudflareSource).toContain(
    'workerName: "webhook-reliability-api"',
  );
  expect(cloudflareSource).toContain(
    'publicOrigin: "https://hookstride.com"',
  );
});
