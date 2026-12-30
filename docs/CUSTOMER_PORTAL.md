# Customer Portal

In Production, open Customer Portal as an owner or admin. Pick a dedicated
HTTP destination and select the exact event routes its customer may manage.
Create connections in Inbound Sources first. Wildcards, default routes,
reference bindings and conditional selectors stay under administrator control.
The customer can see the receiver hostname, change the selected subscriptions
and send one signed test per link. The test counts toward event usage. A saved
routing change may take time to reach delivery workers.

When issuing a link, an owner or admin can separately grant delivery history,
replay, and endpoint management. Existing links do not gain these permissions
automatically. History shows only the delegated endpoint's delivery metadata
and attempt summaries, not payloads or headers. Replay requires history access
and consumes event allowance. Retrying an unconfirmed replay uses the same
request identity for that event and link.

Endpoint management permits creating public HTTPS endpoints using only the
selected exact event connections, editing their name or URL, rotating signing
secrets, and toggling the delegated subscriptions. New endpoints belong to the
issuing customer's anchor endpoint, not the whole project. Changing a URL
rotates its signing secret; copy the new secret once and update the receiver.
Credential-protected destinations must be managed by the workspace. If a
creation response is lost, retry the same creation; rotate the secret explicitly
if the original response cannot be recovered. Revoking or replacing the link
ends access; existing endpoints remain under workspace control. Routing changes
may take time to reach delivery workers.

Free uses Hookstride branding. Flex, Team and active Custom contracts can
set the workspace name, PNG logo and accent. Team and Custom include one
verified customer subdomain per workspace. A downgrade applies to existing
links on their next request. Testing remains a local simulation.

## Sessions

The authenticated dashboard calls
`POST /control/v2/projects/{project_id}/portal-sessions/` with the action
`issue`, a destination UUID, a list of route UUIDs in `routes`, and an optional
`capabilities` list containing `history`, `replay`, or `manage_endpoints`.
Replay also requires history. The returned
token is shown once. Use the dashboard to copy a private link or embed code.
Never put a token in a query string, analytics, logs or a public template.
The link expires after at most 15 minutes, or earlier if the issuing session
expires or is revoked. Replacing a link invalidates the prior one for that
destination. Use Revoke link to end access immediately.

The standalone page reads its URL fragment into memory and removes it from
the address bar. Reopen the original link to refresh. For an embed, insert
the issued element and script only on a trusted, authenticated customer page.
Third-party scripts on that page can see the initial markup. Allow the
portal origin in script-src and connect-src. The component calls
`/api/customer-portal` without cookies. No project API key is needed.

## Custom host

Save a dedicated unused subdomain, publish the exact DNS TXT record displayed
by the dashboard and select Verify domain. Proof lasts 30 days. Configure DNS
routing and a valid HTTPS certificate on your edge. Proxy only GET /portal,
GET /customer-webhooks.js and POST /api/customer-portal to the existing hosted
frontend. Use the hosted origin for upstream TLS and Host, strip cookies and
Authorization, preserve X-Portal-Session and disable request header logging
and response caching. Do not proxy dashboard or login paths. Confirm the
customer page loads over HTTPS before creating and sharing a custom link.
DNS verification alone does not provision hosting or a certificate.
