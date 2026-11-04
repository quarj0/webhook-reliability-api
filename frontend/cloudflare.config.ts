import { bindings, defineConfig, defineWorker } from "cf/config";

// The same frontend ships to independent dev and production Cloudflare Workers.
// Production is opt-in: builds and deployments MUST specify the production name.
const workerName = process.env.HOOKSTRIDE_CF_WORKER_NAME || "hookstride-dev";
if (!["hookstride-dev", "hookstride"].includes(workerName)) {
  throw new Error("Unsupported Hookstride Worker. Use hookstride-dev or hookstride.");
}
const apiOrigin = workerName === "hookstride"
  ? "https://api.hookstride.voteeasy.net"
  : "https://api-dev.hookstride.voteeasy.net";

export default defineConfig({
  worker: defineWorker({
    name: workerName,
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
      // Source-controlled origin prevents accidental cross-environment requests.
      HOOKSTRIDE_BACKEND_ORIGIN: bindings.text(apiOrigin),
      HOOKSTRIDE_PUBLIC_API_ORIGIN: bindings.text(apiOrigin),
      NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: bindings.text(apiOrigin),
      // Store this in Cloudflare as a secret (32+ random characters), never in Git.
      // Explicit declaration protects it from being omitted during cf deploys.
      HOOKSTRIDE_SESSION_SECRET: bindings.secret(),
      // Production Google sign-in secrets remain on the Worker, never in Git.
      // Development retains its existing independently configured bindings.
      GOOGLE_OAUTH_CLIENT_ID: workerName === "hookstride" ? bindings.secret() : undefined,
      GOOGLE_OAUTH_CLIENT_SECRET: workerName === "hookstride" ? bindings.secret() : undefined,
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
