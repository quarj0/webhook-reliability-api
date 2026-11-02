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
    compatibilityDate: "2026-11-02",
    compatibilityFlags: ["nodejs_compat"],
    assets: {
      htmlHandling: "none",
      notFoundHandling: "none",
      runWorkerFirst: ["/*", "!/_next/static/*", "!/*/_next/static/*"],
    },
    env: {
      ASSETS: bindings.assets(),
    },
  }),
});
