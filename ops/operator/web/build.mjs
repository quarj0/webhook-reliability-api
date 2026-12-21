import { copyFile, lstat, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createHash } from "node:crypto";
import { parse } from "parse5";

// Keep the deployed worker's real legacy assets intact. Never copy fixtures,
// Next previews, source maps, or arbitrary files from the repository.
export const OPERATOR_ASSETS = Object.freeze([
  "app.mjs", "desk.html", "desk.mjs", "index.html", "styles.css",
]);

// Use an HTML parser, not a regular expression, to follow browser script-tag
// parsing semantics (including whitespace in closing tags and quoted attributes).
export function deriveNextScriptHashes(html) {
  if (html.length > 1_000_000) throw new Error("Operator HTML is too large");
  const hashes = new Set();
  const visit = node => {
    if (node.tagName === "script" && node.namespaceURI === "http://www.w3.org/1999/xhtml" && !node.attrs.some(attr => attr.name === "src")) {
      const script = (node.childNodes ?? []).map(child => child.value ?? "").join("");
      if (script) hashes.add("'sha256-" + createHash("sha256").update(script, "utf8").digest("base64") + "'");
    }
    for (const child of node.childNodes ?? []) visit(child);
  };
  visit(parse(html));
  if (hashes.size > 128) throw new Error("Too many inline bootstrap scripts");
  return [...hashes];
}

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
  const shell = fileURLToPath(new URL("./out/index.html", import.meta.url));
  if (!(await lstat(shell)).isFile()) throw new Error("Next export is missing");
  const hashes = deriveNextScriptHashes(await readFile(shell, "utf8"));
  if (!hashes.length) throw new Error("Next bootstrap scripts are missing");
  const manifest = fileURLToPath(new URL("./.next/operator-csp.generated.mjs", import.meta.url));
  await writeFile(manifest, `export const NEXT_SCRIPT_HASHES = Object.freeze(${JSON.stringify(hashes)});\n`);
  await buildOperatorAssets(source, output);
  console.log(`Exported ${OPERATOR_ASSETS.length} reviewed operator assets.`);
}
