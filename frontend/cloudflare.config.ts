import { bindings, defineConfig, defineWorker } from "cf/config";

// Beta deployment is isolated. Refuse accidental production worker name overrides.
const betaWorkerName = process.env.HOOKSTRIDE_CF_WORKER_NAME || "hookstride-dev";
if (betaWorkerName !== "hookstride-dev") {
  throw new Error("The dev deployment may only target hookstride-dev.");
}

export default defineConfig({
  worker: defineWorker({
    name: betaWorkerName,
    entrypoint: "vinext/server/fetch-handler",
    // Match the tested Marketlift dev runtime; current pinned workerd supports dates through 2026-10-26.
    compatibilityDate: "2026-10-23",
    compatibilityFlags: ["nodejs_compat"],
    assets: {
      htmlHandling: "none",
      notFoundHandling: "none",
      runWorkerFirst: ["/*", "!/_next/static/*", "!/*/_next/static/*"],
    },
    env: {
      ASSETS: bindings.assets(),
      // Public development endpoints are source-controlled bindings so each
      // Cloudflare Git deployment targets the isolated backend, not production.
      HOOKSTRIDE_BACKEND_ORIGIN: bindings.text("https://api-dev.hookstride.voteeasy.net"),
      HOOKSTRIDE_PUBLIC_API_ORIGIN: bindings.text("https://api-dev.hookstride.voteeasy.net"),
      NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: bindings.text("https://api-dev.hookstride.voteeasy.net"),
      // Store this in Cloudflare as a secret (32+ random characters), never in Git.
      // Explicit declaration protects it from being omitted during cf deploys.
      HOOKSTRIDE_SESSION_SECRET: bindings.secret(),
      // These are optional PUBLIC business particulars, not private credentials.
      // Set Cloudflare Git build variables only after verifying registered details.
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NAME: bindings.text(
        process.env.HOOKSTRIDE_LEGAL_NAME || "Hookstride",
      ),
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_POSTAL_ADDRESS: process.env.HOOKSTRIDE_LEGAL_POSTAL_ADDRESS
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_POSTAL_ADDRESS) : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_NOTICE_EMAIL: process.env.HOOKSTRIDE_LEGAL_NOTICE_EMAIL
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_NOTICE_EMAIL) : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER: process.env.HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER
        ? bindings.text(process.env.HOOKSTRIDE_LEGAL_REGISTRATION_NUMBER) : undefined,
      NEXT_PUBLIC_HOOKSTRIDE_DPC_REGISTRATION_NUMBER: process.env.HOOKSTRIDE_DPC_REGISTRATION_NUMBER
        ? bindings.text(process.env.HOOKSTRIDE_DPC_REGISTRATION_NUMBER) : undefined,
    },
  }),
});
