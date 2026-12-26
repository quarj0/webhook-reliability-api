// Test-only loopback upstream. Never accepts a live credential or talks to a live service.
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:https";
import { dashboardPreflightFixture } from "./dashboard-preflight-fixture.mjs";
import { request as httpRequest } from "node:http";
import { billingFixture } from "./billing-upstream-fixture.mjs";
import { analyticsFixture } from "./advanced-analytics-fixture.mjs";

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
const server = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, async (request, response) => {
  response.setHeader("Content-Type", "application/json");
  response.setHeader("Cache-Control", "private, no-store");
  if (dashboardPreflightFixture(request, response)) return;
  if (analyticsFixture(request, response)) return;
  if (await billingFixture(request, response)) return;
  if (request.method === "POST" && request.url === "/control/v2/support/contact/") {
    // Isolated contact endpoint used to verify actual relay admission.
    let raw = "";
    for await (const chunk of request) raw += chunk;
    const fields = JSON.parse(raw);
    if (fields.email !== "person+tag@example.invalid" || fields.name !== "Fixture Person") {
      response.statusCode = 422;
      response.end(JSON.stringify({ detail: "Unexpected fixture contact." }));
      return;
    }
    response.statusCode = 201;
    response.end(JSON.stringify({ detail: "Fixture contact accepted." }));
    return;
  }
  if (request.method === "GET" && request.url === "/control/v2/me/" && fixtureTokens.has(request.headers.authorization)) {
    response.end(JSON.stringify({ user: { id: 12, public_id: "70ab5928-40d4-4d30-8f20-9f75851fc912", email: "fixture@example.invalid", first_name: "Fixture", last_name: "User" } }));
    return;
  }
  if (request.method === "GET" && fixtureTokens.has(request.headers.authorization)) {
    if (request.url === "/control/v2/security/sessions/?page=1&page_size=50") {
      response.end(JSON.stringify({sessions:[],has_more:false,next_page:null}));
      return;
    }
    const id = "c01a0000-0000-4000-8000-000000000001";
    const ticket = {
      id, reference: "FIXTURE-ACCOUNT-1", subject: "Account delivery request", status: "open",
      updated_at: "2026-12-21T00:00:00Z", email_required: false, assigned: true,
      unread: false, satisfaction: null,
    };
    if (request.url === "/control/v2/support/human/?unread=1") {
      response.end(JSON.stringify({inbox_version:1, accepts_inbox_tickets:true, unread_count:0}));
      return;
    }
    if (request.url === "/control/v2/support/human/?page=1") {
      response.end(JSON.stringify({tickets:[ticket], next_page:null}));
      return;
    }
    if (request.url === "/control/v2/support/human/" + id + "/?page=1") {
      response.end(JSON.stringify({...ticket, description:"Fixture account-owned ticket.",
        transcript:[{id:"1", role:"user", content:"Fixture account transcript.", created_at:ticket.updated_at}],
        messages:[{id:"2", role:"staff", content:"Fixture support follow-up.", created_at:ticket.updated_at}],
        next_page:null, last_staff_message_id:null}));
      return;
    }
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
// Production enforces a real same-origin HTTPS browser request. Keep the older
// HTTP browser fixtures, expose a separate loopback TLS listener for tests
// that intentionally travel through the production mutation guards.
const browserTls = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
  const upstream = httpRequest({
    hostname:"127.0.0.1", port:3213, path:request.url, method:request.method,
    headers:{...request.headers, "x-forwarded-proto":"https"},
  }, result => {
    response.writeHead(result.statusCode ?? 502, result.headers);
    result.pipe(response);
  });
  upstream.on("error", () => {
    if (!response.headersSent) response.writeHead(502);
    response.end();
  });
  request.pipe(upstream);
});
await new Promise(resolve => browserTls.listen(3215, "127.0.0.1", resolve));
const child = spawn(process.execPath, [
  "node_modules/next/dist/bin/next",
  process.env.HOOKSTRIDE_LOCAL_TEST_NEXT_DEV === "1" ? "dev" : "start",
  "--hostname", "127.0.0.1", "--port", "3213",
], { stdio: "inherit", env: {
  ...process.env,
  HOOKSTRIDE_BACKEND_ORIGIN: "https://127.0.0.1:" + server.address().port,
  // Synthetic local start-route fixtures. The test does not follow Google
  // redirects and the callback is rejected before any token request.
  GOOGLE_OAUTH_CLIENT_ID: "fixture-only-client.apps.googleusercontent.com",
  GOOGLE_OAUTH_CLIENT_SECRET: "fixture-only-not-a-real-secret",
  HOOKSTRIDE_PUBLIC_SITE_ORIGIN: "",
  HOOKSTRIDE_GOOGLE_REDIRECT_URI: "",
  NODE_EXTRA_CA_CERTS: cert,
} });
const cleanup = () => { browserTls.close(); server.close(); rmSync(dir, { recursive: true, force: true }); };
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
child.on("exit", code => { cleanup(); process.exitCode = code ?? 0; });
