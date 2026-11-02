import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

// Cloudflare Workers Builds uses npm ci on the committed lockfile. The beta
// project currently has Vinext but no Wrangler package, while
// @vinext/cloudflare/deploy invokes Wrangler directly from node_modules.
// Install a pinned Wrangler only if it is missing; never mutate the lockfile
// during a Cloudflare deployment. A lockfile-pinned devDependency is preferable
// when the local npm registry is available to regenerate package-lock.json.
const wrangler = resolve("node_modules/wrangler/bin/wrangler.js");
if (!existsSync(wrangler)) {
  const npm = process.platform === "win32" ? "npm.cmd" : "npm";
  const args = [
    "install",
    "--no-save",
    "--package-lock=false",
    "--no-audit",
    "--no-fund",
    "wrangler@4.145.0",
  ];
  console.log("[hookstride-dev] Installing pinned Wrangler 4.145.0 for Cloudflare deploy");
  const child = spawnSync(npm, args, { stdio: "inherit" });
  if (child.error) {
    console.error("[hookstride-dev] Wrangler installation failed:", child.error.message);
    process.exit(1);
  }
  if (child.status !== 0) process.exit(child.status ?? 1);
  if (!existsSync(wrangler)) {
    console.error("[hookstride-dev] npm exited successfully but Wrangler binary is missing");
    process.exit(1);
  }
} else {
  console.log("[hookstride-dev] Wrangler is already installed");
}
