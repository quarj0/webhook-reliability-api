// Real Next adapter with an isolated HTTP fixture. Never uses hosted records.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createCipheriv, createHash, randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";

const ws = "11111111-1111-1111-1111-111111111111";
const projectId = "22222222-2222-2222-2222-222222222222";
const reqId = "33333333-3333-3333-3333-333333333333";
const receiptId = "44444444-4444-4444-4444-444444444444";
const upstream = "/control/v2/testing/workspaces/" + ws + "/projects/";
const userToken = "whrctl_hermetic_testing";
const project = {
  id: projectId, account_id: ws, name: "Fixture", environment: "testing", is_active: true,
  role: "owner", updated_at: "2026-01-01T12:00:00Z", synthetic_hidden: "not forwarded",
};
const receipt = {
  id: receiptId, submitted_at: "2026-01-01T12:00:00Z",
  expires_at: "2026-01-03T12:00:00Z", status: "simulated",
};
const seen = [];
let disabled = false;
let inconsistent = false;
let limit = 5;
let publicIdentity = null;
const opaque = '70ab5928-40d4-4d30-8f20-9f75851fc912';
const fixture = createServer(async (request, response) => {
  assert.equal(request.headers.authorization, "Bearer " + userToken);
  let raw = ""; for await (const chunk of request) raw += chunk;
  const { method, url } = request;
  seen.push([method, url, raw ? JSON.parse(raw) : null]);
  const send = (status, data) => {
    response.writeHead(status, { "Content-Type": "application/json" });
    response.end(data ? JSON.stringify(data) : undefined);
  };
  if (disabled) return send(404);
  if (method === "GET" && url === "/control/v2/me/") return send(200,{
    user:{id:12,public_id:publicIdentity,email:"fixture@example.invalid",first_name:"Fixture",last_name:"User",secret:"never relay"},
    memberships:[{account_id:ws,account_name:"Actual workspace",role:"owner",secret:"never relay"}],
  });
  if (!url.startsWith(upstream)) return send(404);
  const subroute = url.slice(upstream.length);
  if (method === "GET" && subroute === "") return send(200, {
    projects: [{ ...project, ...(inconsistent ? { environment: "production" } : {}) }], limit,
  });
  if (method === "POST" && subroute === "") return send(201, project);
  if (method === "PATCH" && subroute === projectId + "/") return send(200, {
    ...project, name: JSON.parse(raw).name,
  });
  if (method === "DELETE" && subroute === projectId + "/") return send(204);
  if (subroute === projectId + "/simulations/") {
    if (method === "POST") return send(201, receipt);
    return send(200, { results: [receipt], next_after: null });
  }
  return send(404);
});
const reservation = createServer().listen(0, "127.0.0.1");
fixture.listen(0, "127.0.0.1");
await Promise.all([once(reservation, "listening"), once(fixture, "listening")]);
const port = reservation.address().port;
reservation.close();
const origin = "http://127.0.0.1:" + port;
const key = randomBytes(32).toString("hex");
const iv = randomBytes(12);
const cipher = createCipheriv("aes-256-gcm", createHash("sha256").update(key).digest(), iv);
const sealed = Buffer.concat([
  cipher.update(JSON.stringify({ version: 1, token: userToken, expiresAt: Date.now() + 3600000 })),
  cipher.final(),
]);
const headers = {
  Origin: origin,
  Cookie: "hookstride_web_session=" + Buffer.concat([iv, cipher.getAuthTag(), sealed]).toString("base64url"),
  "Content-Type": "application/json",
};
const server = spawn(process.execPath, [
  "node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", String(port),
], {
  env: { ...process.env, NEXT_TELEMETRY_DISABLED: "1",
    HOOKSTRIDE_SESSION_SECRET: key, HOOKSTRIDE_BACKEND_ORIGIN: "http://127.0.0.1:" + fixture.address().port },
  stdio: "inherit",
});
try {
  for (let i = 0; ; i++) {
    if (i === 120 || server.exitCode !== null) throw Error("Isolated Next fixture did not start");
    if (await fetch(origin + "/login").then(r => r.ok, () => false)) break;
    await delay(250);
  }
  const url = origin + "/api/dashboard/testing";
  const list = url + "?workspace=" + ws;
  const mutate = (data, originHeader = origin) => fetch(url, {
    headers: { ...headers, Origin: originHeader }, method: "POST",
    body: JSON.stringify({ workspace_id: ws, ...data }),
  });
  assert.equal((await fetch(list)).status, 401);
  assert.equal((await mutate({ action: "create_project", name: "Fixture" }, "https://wrong.test")).status, 403);
  assert.equal((await fetch(list + "&workspace=" + projectId, { headers })).status, 400);
  assert.equal((await mutate({ action: "create_project", environment: "production", name: "Fixture" })).status, 400);
  assert.equal((await mutate({ action: "create_project", name: "x".repeat(17*1024) })).status, 400);
  assert.equal(seen.length, 0);
  const profile = await fetch(url+"?section=workspaces",{headers});
  assert.equal(profile.status,200);
  assert.deepEqual(await profile.json(),{
    user:{id:null,public_id:null,email:"fixture@example.invalid",first_name:"Fixture",last_name:"User"},
    memberships:[{account_id:ws,account_name:"Actual workspace",role:"owner"}],
    projects:[],capabilities:{},
  });
  publicIdentity=opaque;
  const identified=await fetch(url+"?section=workspaces",{headers});
  assert.equal(identified.status,200);
  assert.deepEqual((await identified.json()).user,{
    id:opaque,public_id:opaque,email:"fixture@example.invalid",first_name:"Fixture",last_name:"User",
  });
  const first = await fetch(list, { headers });
  assert.equal(first.status, 200);
  assert.equal(first.headers.get("Cache-Control"), "private, no-store");
  const firstBody = await first.json();
  assert.equal(firstBody.projects[0].synthetic_hidden, undefined);
  assert.equal(firstBody.limit, 5);
  for (limit of [1, 3, 10]) {
    const result = await fetch(list, { headers });
    assert.equal(result.status, 200);
    assert.equal((await result.json()).limit, limit);
  }
  limit = 0;
  assert.equal((await fetch(list, { headers })).status, 503);
  limit = 5;
  assert.equal((await mutate({ action: "create_project", name: "Fixture" })).status, 201);
  assert.equal((await mutate({ action: "rename_project", project_id: projectId, name: "Renamed" })).status, 200);
  assert.equal((await mutate({
    action: "simulate", project_id: projectId, request_id: reqId, destination: "https://wrong.test",
  })).status, 400);
  assert.equal((await mutate({ action: "simulate", project_id: projectId, request_id: reqId })).status, 201);
  const history = await fetch(list + "&project=" + projectId + "&section=simulations", { headers });
  assert.deepEqual(await history.json(), { results: [receipt], next_after: null });
  assert.equal((await mutate({ action: "delete_project", project_id: projectId, name: "Renamed" })).status, 204);
  inconsistent = true;
  assert.equal((await fetch(list, { headers })).status, 503);
  disabled = true;
  assert.equal((await fetch(list, { headers })).status, 404);
  assert.equal(seen.length, 14);
  assert(seen.every(([, path]) => path === "/control/v2/me/" || path.startsWith(upstream)));
  console.log("Testing BFF workspace, session, origin, projected metadata and unavailable backend behavior passed.");
} finally {
  server.kill();
  fixture.close();
}
