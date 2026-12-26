import { bindings, defineConfig, defineWorker } from "cf/config";

// A plain `pnpm deploy:vinext` on main must target production.
// The dev deploy script sets HOOKSTRIDE_CF_ENV=dev explicitly.
const deploymentEnvironment = process.env.HOOKSTRIDE_CF_ENV || "production";
const deploymentTargets = {
  dev: {
    workerName: "hookstride-dev",
    publicOrigin: "https://hookstride-dev.quarjoba.workers.dev",
    backendOrigin: "https://api-dev.hookstride.com",
    compatibilityDate: "2026-10-23",
    workersDev: true,
    previewUrls: true,
    domains: [],
  },
  production: {
    workerName: "webhook-reliability-api",
    publicOrigin: "https://hookstride.com",
    backendOrigin: "https://api.hookstride.com",
    compatibilityDate: "2026-11-04",
    workersDev: false,
    previewUrls: false,
    // Match both custom domains already attached to the production Worker.
    // Redirect www to the apex using a Cloudflare Redirect Rule.
    // Keep the remote Dashboard order for strict config comparison.
    domains: ["www.hookstride.com", "hookstride.com"],
  },
} as const;

if (deploymentEnvironment !== "dev" && deploymentEnvironment !== "production") {
  throw new Error("HOOKSTRIDE_CF_ENV must be either dev or production.");
}

const target = deploymentTargets[deploymentEnvironment];
const workerName = process.env.HOOKSTRIDE_CF_WORKER_NAME || target.workerName;
if (workerName !== target.workerName) {
  throw new Error(
    `The ${deploymentEnvironment} deployment may only target ${target.workerName}.`,
  );
}

export default defineConfig({
  worker: defineWorker({
    name: workerName,
    entrypoint: "vinext/server/fetch-handler",
    compatibilityDate: target.compatibilityDate,
    compatibilityFlags: ["nodejs_compat"],
    workersDev: target.workersDev,
    previewUrls: target.previewUrls,
    domains: [...target.domains],
    assets: {
      htmlHandling: "none",
      notFoundHandling: "none",
      runWorkerFirst: ["/*", "!/_next/static/*", "!/*/_next/static/*"],
    },
    env: {
      ASSETS: bindings.assets(),
      HOOKSTRIDE_PUBLIC_SITE_ORIGIN: bindings.text(target.publicOrigin),
      HOOKSTRIDE_BACKEND_ORIGIN: bindings.text(target.backendOrigin),
      HOOKSTRIDE_PUBLIC_API_ORIGIN: bindings.text(target.backendOrigin),
      // This monitor observes production. Never label its history as staging.
      ...(deploymentEnvironment === "production"
        ? {
            HOOKSTRIDE_MONITOR_PUBLIC_REPORT_URL: bindings.text(
              "https://monitor.hookstride.com/report.json",
            ),
          }
        : {}),
      // The Google callback is derived from HOOKSTRIDE_PUBLIC_SITE_ORIGIN
      // at request time, without introducing a new remote Worker variable.
      NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: bindings.text(target.backendOrigin),
      // Store this in Cloudflare as a secret (32+ random characters), never in Git.
      // Explicit declaration protects it from being omitted during cf deploys.
      HOOKSTRIDE_SESSION_SECRET: bindings.secret(),
      // Only the configured Cloudflare edge may attest CF-Connecting-IP.
      HOOKSTRIDE_LOGIN_METADATA_EDGE: bindings.text("cloudflare"),
      // HOOKSTRIDE_LOGIN_METADATA_SECRET is an optional encrypted runtime
      // secret, not a deployment requirement. cf preserves existing undeclared
      // secret bindings (pinned beta.20; regression tests verify its upload).
      // The matching Django key enables the HMAC automatically when provisioned.
      // Production declares its required encrypted Google secrets. The dev
      // Worker can use separate, encrypted runtime secrets of the same names
      // once provisioned. Keep them optional in dev: cf retains existing
      // undeclared secret_text bindings, without breaking email/MFA deploys
      // when a dedicated Google client has not yet been configured.
      ...(deploymentEnvironment === "production"
        ? {
            GOOGLE_OAUTH_CLIENT_ID: bindings.secret(),
            GOOGLE_OAUTH_CLIENT_SECRET: bindings.secret(),
          }
        : {}),
      // These are optional PUBLIC business particulars, not private credentials.
      // Set Cloudflare Git build variables only after verifying registered details.
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NAME: bindings.text(
        process.env.HOOKSTRIDE_LEGAL_NAME || "Hookstride",
      ),
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_POSTAL_ADDRESS: process.env
        .HOOKSTRIDE_LEGAL_POSTAL_ADDRESS
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_POSTAL_ADDRESS)
        : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NOTICE_EMAIL: process.env
        .HOOKSTRIDE_LEGAL_NOTICE_EMAIL
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_NOTICE_EMAIL)
        : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER: process.env
        .HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER)
        : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_DPC_REGISTRATION_NUMBER: process.env
        .HOOKSTRIDE_DPC_REGISTRATION_NUMBER
        ? bindings.text(process.env.HOOKSTRIDE_DPC_REGISTRATION_NUMBER)
        : undefined,
    },
  }),
});
