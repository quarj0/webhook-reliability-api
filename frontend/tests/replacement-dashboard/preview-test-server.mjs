// Isolated test-only UI fixture. The application routes never expose this preview.
import { spawn } from "node:child_process";
import { cpSync, mkdtempSync, rmSync, symlinkSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const source = process.cwd();
const dir = mkdtempSync(join(tmpdir(), "hookstride-preview-tests-"));
for (const item of ["src", "public", "package.json", "tsconfig.json", "next.config.ts", "postcss.config.mjs", "next-env.d.ts"]) {
  if (existsSync(join(source, item))) cpSync(join(source, item), join(dir, item), { recursive: true });
}
symlinkSync(join(source, "node_modules"), join(dir, "node_modules"), "dir");
writeFileSync(join(dir, "src/app/dashboard/page.tsx"), `
import Dashboard from "@/components/new-dashboard/dashboard";
import "@/components/new-dashboard/dashboard.css";
export default function PreviewFixture() {
  return <Dashboard initialEnvironment="Testing" authenticated={false} />;
}
`);
const child = spawn(process.execPath, [
  resolve(source, "node_modules/next/dist/bin/next"), "dev", "--webpack",
  "--hostname", "127.0.0.1", "--port", "3214",
], { cwd: dir, stdio: "inherit", env: {
  ...process.env,
  NEXT_TELEMETRY_DISABLED: "1",
  // Preview fixture explicitly has no live upstream.
  HOOKSTRIDE_BACKEND_ORIGIN: "https://127.0.0.1:9",
} });
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
child.on("exit", code => {
  rmSync(dir, { recursive: true, force: true });
  process.exitCode = code ?? 0;
});
