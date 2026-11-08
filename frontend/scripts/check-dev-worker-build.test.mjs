import { spawnSync } from "node:child_process";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import test from "node:test";

const checker = join(dirname(fileURLToPath(import.meta.url)), "check-dev-worker-build.mjs");

function check(branch, sha = "") {
  const env = {
    ...process.env,
    WORKERS_CI_BRANCH: branch,
    WORKERS_CI_COMMIT_SHA: sha,
  };
  return spawnSync(process.execPath, [checker], {
    env,
    encoding: "utf8",
  });
}

test("refuses main branch even when dev deployment script is selected", () => {
  const result = check("main", "0123456789abcdef");
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Refusing hookstride-dev deploy/);
  assert.match(result.stderr, /frontend-dev/);
});

test("accepts frontend-dev and reports the revision", () => {
  const result = check("frontend-dev", "0123456789abcdef");
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /frontend-dev at 0123456789ab/);
  assert.match(result.stdout, /mode: dev/);
});

test("permits local deployment without a Cloudflare branch value", () => {
  const result = check("");
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /local\/unreported/);
});

test("refuses unrelated branches to protect staging", () => {
  const result = check("backend-dev");
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /backend-dev/);
});
