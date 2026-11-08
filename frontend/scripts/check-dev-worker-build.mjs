// Fail before a build if a Cloudflare Git integration accidentally checks out
// main or another branch while targeting hookstride-dev. Never inspect secrets.
const branch = process.env.WORKERS_CI_BRANCH?.trim();
const sha = process.env.WORKERS_CI_COMMIT_SHA?.trim();

if (branch && branch !== "frontend-dev") {
  console.error(
    `Refusing hookstride-dev deploy: Cloudflare checked out ${branch}. ` +
      "Set hookstride-dev → Settings → Build → Branch control to frontend-dev.",
  );
  process.exitCode = 1;
} else {
  console.log(
    `hookstride-dev deployment source: ${branch || "local/unreported"}` +
      (sha ? ` at ${sha.slice(0, 12)}` : ""),
  );
  console.log("Vinext build/deploy mode: dev (production OAuth secrets not required).");
}
