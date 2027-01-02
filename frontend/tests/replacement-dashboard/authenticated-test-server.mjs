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
import { workspaceInvitationFixture } from "./workspace-invitation-fixture.mjs";
import { workspaceAllowanceFixture } from "./workspace-allowance-fixture.mjs";
import { destinationRegistrationReplayFixture } from "./destination-registration-replay-fixture.mjs";
import { overviewSecretCopyFixture } from "./overview-secret-copy-fixture.mjs";
import { deadLetterQueueFixture } from "./dead-letter-queue-fixture.mjs";
import { studioDraftFixture } from "./studio-draft-fixture.mjs";
import { testingStudioDraftFixture } from "./testing-studio-draft-fixture.mjs";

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
  if (await studioDraftFixture(request,response)) return;
  if (await testingStudioDraftFixture(request,response)) return;
  if (request.headers.authorization === "Bearer whrctl_studio_pending_fixture_only" &&
      request.method === "GET" && /^\/control\/v2\/projects\/11111111-1111-1111-1111-111111111111\/destinations\/44444444-4444-4444-4444-444444444444\/go-test\/(?:studio\/)?session\/$/.test(request.url ?? "")) {
    response.statusCode=503;
    response.end(JSON.stringify({code:"PROJECT_DELIVERY_PENDING",detail:"Production delivery setup is pending. No test was sent."}));
    return;
  }
  // Only synthetic signed session credentials may exercise canonical test routes.
  if (request.headers.authorization === "Bearer whrctl_studio_session_fixture_only") {
    const project = "11111111-1111-1111-1111-111111111111";
    const destination = "44444444-4444-4444-4444-444444444444";
    const path = `/control/v2/projects/${project}/destinations/${destination}/go-test/`;
    const unavailable = `/control/v2/projects/${project}/destinations/33333333-3333-3333-3333-333333333333/go-test/`;
    if ([unavailable+"session/", unavailable+"studio/session/"].includes(request.url) &&
        !request.headers["x-hookstride-delivery-key"]) {
      response.statusCode=503;
      response.end(JSON.stringify({detail:"Fixture private service unavailable."}));return;
    }
    if (![path+"session/",path+"studio/session/"].includes(request.url) ||
        request.headers["x-hookstride-delivery-key"]) {
      response.statusCode=404;
      response.end(JSON.stringify({detail:"Fixture session route unavailable."}));
      return;
    }
    const workflow=request.url===path+"studio/session/"?"test_studio_v1":"destination_quick_test_v1";
    const receipt={project,destination,workflow,authorization:"dashboard_session"};
    if(request.method==="GET"){
      response.end(JSON.stringify({...receipt,dispatch:"live"}));
      return;
    }
    if(request.method==="POST"){
      let raw="";
      for await(const chunk of request)raw+=chunk;
      const body=JSON.parse(raw);
      const fields=workflow==="test_studio_v1"?["request_id","workflow","event_type","payload_json"]:["request_id"];
      if(Object.keys(body).length!==fields.length||Object.keys(body).some(key=>!fields.includes(key))){
        response.statusCode=400;
        response.end(JSON.stringify({detail:"Unexpected fixture test body."}));return;
      }
      response.statusCode=202;
      response.end(JSON.stringify({...receipt,id:"77777777-7777-7777-7777-777777777777",
        request_id:body.request_id,destination:body.event_type==="wrong.receipt"?"33333333-3333-3333-3333-333333333333":destination}));
      return;
    }
    response.statusCode=405;response.end("{}");return;
  }
  if (dashboardPreflightFixture(request, response)) return;
  if (analyticsFixture(request, response)) return;
  if (await workspaceInvitationFixture(request, response)) return;
  if (workspaceAllowanceFixture(request, response)) return;
  if (await billingFixture(request, response)) return;
  if (await destinationRegistrationReplayFixture(request, response)) return;
  if (await deadLetterQueueFixture(request, response)) return;
  if (await overviewSecretCopyFixture(request, response)) return;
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
    if (request.url === "/control/v2/projects/?environment=production") {
      response.setHeader("X-Hookstride-Project-Environment", "v1:production");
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
