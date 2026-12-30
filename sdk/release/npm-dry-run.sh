#!/usr/bin/env bash
# This is only a dry run. No registry credentials, CI publish token or upload.
set -euo pipefail
source_dir="$(realpath "$1")"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT

mkdir -p "$tmp"/{package,home,consumer}
export HOME="$tmp/home"
export npm_config_userconfig="$tmp/home/.npmrc"
export npm_config_cache="$tmp/cache"
export npm_config_offline=true
unset NODE_AUTH_TOKEN NPM_TOKEN
cd "$tmp/package"
for file in package.json README.md LICENSE index.js index.d.ts index.test.js; do
    cp -- "$source_dir/$file" .
done
node --input-type=module <<'JS'
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
const p = JSON.parse(readFileSync('package.json', 'utf8'));
assert.equal(p.name, '@hookstride/node');
assert.equal(p.license, 'MIT');
assert.equal(p.private, true);
assert.match(p.version, /^\d+\.\d+\.\d+$/);
delete p.private;
p.publishConfig = { access: 'public', registry: 'https://registry.npmjs.org/' };
writeFileSync('package.json', JSON.stringify(p, null, 2) + '\n');
JS
npm test
npm publish --dry-run --offline --ignore-scripts --access public
archive="$(npm pack --ignore-scripts --pack-destination "$tmp" --silent)"
test -n "$archive"
tar -tzf "$tmp/$archive" | sort > "$tmp/members"
printf '%s\n' package/LICENSE package/README.md package/index.d.ts package/index.js package/package.json \
    | sort > "$tmp/expected"
diff -u "$tmp/expected" "$tmp/members"

cd "$tmp/consumer"
printf '%s\n' '{"private":true,"type":"module"}' > package.json
npm install --offline --ignore-scripts --no-audit --no-fund --no-package-lock "$tmp/$archive"
test -f node_modules/@hookstride/node/index.d.ts
node --input-type=module <<'JS'
import assert from 'node:assert/strict';
import { Hookstride, HookstrideError, verifyDelivery, verifySignature } from '@hookstride/node';
for (const symbol of [Hookstride, HookstrideError, verifyDelivery, verifySignature]) {
  assert.equal(typeof symbol, 'function');
}
JS
