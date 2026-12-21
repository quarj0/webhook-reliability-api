// Test-only loopback upstream. Never accepts a live credential or talks to a live service.
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:https";

const dir = mkdtempSync(join(tmpdir(), "hookstride-dashboard-auth-"));
const key = join(dir, "key.pem"), cert = join(dir, "cert.pem");
const generated = spawnSync("openssl", [
  "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
  "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
  "-keyout", key, "-out", cert,
], { stdio: "ignore" });
if (generated.status !== 0) throw new Error("Could not generate isolated test TLS certificate");

const fixtureTokens = new Set([
  "Bearer whrctl_fixture_not_a_real_token",
  "Bearer whrctl_fixture_not_real",
]);
const server = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Cache-Control", "private, no-store");
  if (request.method === "GET" && request.url === "/control/v2/me/" && fixtureTokens.has(request.headers.authorization)) {
    response.end(JSON.stringify({ user: { id: 12, email: "fixture@example.invalid", first_name: "Fixture", last_name: "User" } }));
    return;
  }
  if (request.method === "GET" && request.headers.authorization === "Bearer whrctl_fixture_delivery_security") {
    const project = "11111111-1111-1111-1111-111111111111";
    const workspace = "22222222-2222-2222-2222-222222222222";
    if (request.url === "/control/v2/projects/?environment=hookstride_invalid_environment") {
      response.statusCode = 400;
      response.end(JSON.stringify({environment:["Invalid environment"]}));
      return;
    }
    if (request.url === "/control/v2/projects/?environment=production") {
      response.end(JSON.stringify([{id:project,account_id:workspace,name:"Fixture",slug:"fixture",environment:"production",role:"viewer",is_active:true}]));
      return;
    }
    if (request.url === "/control/v2/projects/" + project + "/delivery-security/") {
      response.end(JSON.stringify({project_id:project,environment:"production",policy_version:1,
        public_destination_policy:"required",diagnostic_redaction_policy:"required",runtime_verification:"recent_worker_observation",
        observed_at:new Date().toISOString(), internal_network:"must-not-forward"}));
      return;
    }
  }
  response.statusCode = 401;
  response.end(JSON.stringify({ detail: "Invalid fixture session" }));
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const child = spawn(process.execPath, [
  "node_modules/next/dist/bin/next",
  process.env.HOOKSTRIDE_LOCAL_TEST_NEXT_DEV === "1" ? "dev" : "start",
  "--hostname", "127.0.0.1", "--port", "3213",
], { stdio: "inherit", env: {
  ...process.env,
  HOOKSTRIDE_BACKEND_ORIGIN: "https://127.0.0.1:" + server.address().port,
  NODE_EXTRA_CA_CERTS: cert,
} });
const cleanup = () => { server.close(); rmSync(dir, { recursive: true, force: true }); };
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
child.on("exit", code => { cleanup(); process.exitCode = code ?? 0; });
