// Isolated synthetic provider receipts; never sends mail or calls a remote service.
const workspace = "22222222-2222-4222-8222-222222222222";
const project = "11111111-1111-4111-8111-111111111111";
const initial = "33333333-3333-4333-8333-333333333333";
const replacement = "44444444-4444-4444-8444-444444444444";
const member = "55555555-5555-4555-8555-555555555555";
const states = new Map();

export async function workspaceInvitationFixture(req, res) {
  const token = req.headers.authorization ?? "";
  const match = /^Bearer whrctl_fixture_invitation_(accepted|legacy|foreign|denied)_([a-f0-9]{16})$/.exec(token);
  if (!match) return false;
  const scenario = match[1], url = new URL(req.url, "https://fixture.invalid");
  const root = "/control/v2/workspaces/" + workspace;
  const state = states.get(token) ?? { invitation: null };
  states.set(token, state);
  const send = (status, data) => { res.statusCode = status; res.end(JSON.stringify(data)); return true; };
  if (req.method === "GET" && url.pathname === "/control/v2/me/") return send(200, {
    user: { id: 12, public_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", email: "owner@example.invalid", first_name:"Fixture", last_name:"Owner" },
    memberships: [{ account_id: workspace, account_name: "Invite fixture", role: "owner" }],
  });
  if (req.method === "GET" && url.pathname === "/control/v2/projects/") {
    if (url.searchParams.get("environment") !== "production") return send(400, {});
    res.setHeader("X-Hookstride-Project-Environment", "v1:production");
    return send(200, [{ id: project, account_id: workspace, name: "Invite project", slug: "invite-project", role: "owner", environment: "production", is_active: true }]);
  }
  if (req.method === "GET" && url.pathname === root + "/team/") return send(200, {
    account: { id: workspace, name: "Invite fixture" }, role: "owner", can_invite: true,
    members: [{ id: member, email: "owner@example.invalid", role: "owner" }],
    invitations: state.invitation ? [{ id: state.invitation, email: "invitee@example.invalid", role: "viewer" }] : [],
  });
  if (req.method === "GET" && url.pathname === root + "/saml/") return send(403, { detail: "Protected SSO fixture" });
  if (req.method === "POST" && [root + "/team/", root + "/invitations/" + initial + "/resend/"].includes(url.pathname)) {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const resend = url.pathname !== root + "/team/";
    if (resend ? Object.keys(body).length !== 0 || state.invitation !== initial : body.email !== "invitee@example.invalid" || body.role !== "viewer") return send(400, {});
    if (scenario === "denied") return send(400, { detail: "Invitation email acceptance could not be confirmed. Refresh the roster before retrying." });
    const id = resend ? replacement : initial;
    state.invitation = id;
    if (scenario === "legacy") return send(201, { id, sent: true });
    return send(201, { id, sent: true, email_dispatch: "provider_accepted",
      workspace_id: scenario === "foreign" ? project : workspace, expires_at: "2027-01-05T00:00:00Z" });
  }
  return send(404, {});
}
