import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, readdir, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { buildOperatorAssets, OPERATOR_ASSETS } from "./build.mjs";

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), "operator-assets-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const source = join(root, "public");
  const output = join(root, "out");
  await mkdir(source);
  await mkdir(output);
  for (const name of OPERATOR_ASSETS) {
    await writeFile(join(source, name), Buffer.from(`existing asset: ${name}\n`));
  }
  return { source, output };
}

test("exports exactly the byte-identical allowlist and removes stale output", async (t) => {
  const { source, output } = await fixture(t);
  await writeFile(join(source, "unapproved.json"), "do not export");
  await writeFile(join(output, "stale.html"), "do not keep");
  await buildOperatorAssets(source, output);
  assert.deepEqual((await readdir(output)).sort(), [...OPERATOR_ASSETS].sort());
  for (const name of OPERATOR_ASSETS) {
    assert.deepEqual(await readFile(join(output, name)), await readFile(join(source, name)));
  }
  await buildOperatorAssets(source, output);
  assert.deepEqual((await readdir(output)).sort(), [...OPERATOR_ASSETS].sort());
});

test("fails closed for missing or symlinked assets and preserves prior export", async (t) => {
  const { source, output } = await fixture(t);
  await writeFile(join(output, "index.html"), "previous export");
  await rm(join(source, "desk.html"));
  await assert.rejects(buildOperatorAssets(source, output), { code: "ENOENT" });
  await symlink(join(source, "index.html"), join(source, "desk.html"));
  await assert.rejects(buildOperatorAssets(source, output), /not a regular file/);
  assert.equal(await readFile(join(output, "index.html"), "utf8"), "previous export");
});
