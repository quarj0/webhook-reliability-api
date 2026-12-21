import { copyFile, lstat, mkdtemp, rename, rm } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// Keep the deployed worker's real legacy assets intact. Never copy fixtures,
// Next previews, source maps, or arbitrary files from the repository.
export const OPERATOR_ASSETS = Object.freeze([
  "app.mjs", "desk.html", "desk.mjs", "index.html", "styles.css",
]);

export async function buildOperatorAssets(source, output) {
  // Validate everything before replacing a previous generated export.
  for (const name of OPERATOR_ASSETS) {
    if (!(await lstat(join(source, name))).isFile()) {
      throw new Error(`Operator asset is not a regular file: ${name}`);
    }
  }
  const staging = await mkdtemp(join(dirname(output), `.${basename(output)}-`));
  try {
    for (const name of OPERATOR_ASSETS) {
      await copyFile(join(source, name), join(staging, name));
    }
    await rm(output, { recursive: true, force: true });
    await rename(staging, output);
  } finally {
    await rm(staging, { recursive: true, force: true });
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const source = fileURLToPath(new URL("../public/", import.meta.url));
  const output = fileURLToPath(new URL("./out/legacy", import.meta.url));
  if (!(await lstat(fileURLToPath(new URL("./out/index.html", import.meta.url)))).isFile()) throw new Error("Next export is missing");
  await buildOperatorAssets(source, output);
  console.log(`Exported ${OPERATOR_ASSETS.length} reviewed operator assets.`);
}
