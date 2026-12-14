import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  // Legal and documentation pages contain intentional apostrophes and quotes.
  // This is a presentational rule; keep all security and React Hooks rules enabled.
  { rules: { "react/no-unescaped-entities": "off" } },
  globalIgnores([
    ".next/**",
    ".cloudflare/**",
    ".wrangler/**",
    ".vinext/**",
    "out/**",
    "build/**",
    "dist/**",
    "coverage/**",
    "playwright-report/**",
    "test-results/**",
    "next-env.d.ts",
  ]),
]);
