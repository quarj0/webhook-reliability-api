import { bindings, defineConfig, defineWorker } from "cf/config";

// A plain `pnpm deploy:vinext` on main must target production.
// The dev deploy script selects BOTH HOOKSTRIDE_CF_ENV=dev and --env dev,
// so the Vite build and cf deploy consume the same environment mode.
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

export default defineConfig(({ mode }) => {
  const deploymentEnvironment = process.env.HOOKSTRIDE_CF_ENV || "production";
  if (deploymentEnvironment !== "dev" && deploymentEnvironment !== "production") {
    throw new Error("HOOKSTRIDE_CF_ENV must be either dev or production.");
  }
  // The mode belongs to the Vite/cf build, not NODE_ENV. Explicitly require
  // the two selectors to agree for dev, so a production-mode build cannot
  // accidentally collect production-only Google OAuth secret bindings.
  if (deploymentEnvironment === "dev" && mode !== "dev") {
    throw new Error("The dev Worker must be built and deployed with --env dev.");
  }
  if (deploymentEnvironment === "production" && mode === "dev") {
    throw new Error("The dev build mode cannot deploy the production Worker.");
  }

  const target = deploymentTargets[deploymentEnvironment];
  const workerName = process.env.HOOKSTRIDE_CF_WORKER_NAME || target.workerName;
  if (workerName !== target.workerName) {
    throw new Error(
      `The ${deploymentEnvironment} deployment may only target ${target.workerName}.`,
    );
  }

  return {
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
      // The Google callback is derived from HOOKSTRIDE_PUBLIC_SITE_ORIGIN
      // at request time, without introducing a new remote Worker variable.
      NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN: bindings.text(target.backendOrigin),
      // Store this in Cloudflare as a secret (32+ random characters), never in Git.
      // Explicit declaration protects it from being omitted during cf deploys.
      HOOKSTRIDE_SESSION_SECRET: bindings.secret(),
      // Production keeps the existing encrypted Google OAuth secrets. The
      // development mode explicitly omits these binding keys altogether.
      // cf config supports undefined for conditional bindings.
      GOOGLE_OAUTH_CLIENT_ID:
        deploymentEnvironment === "production" ? bindings.secret() : undefined,
      GOOGLE_OAUTH_CLIENT_SECRET:
        deploymentEnvironment === "production" ? bindings.secret() : undefined,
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
  };
});
