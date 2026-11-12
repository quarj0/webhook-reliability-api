# Inbound edge and trusted client IP acceptance

Inbound remains disabled by default. Application validation and local tests
cannot prove the deployed WAF, origin access restrictions or network firewall.
Keep the independent review and environment gates open until evidence exists.

`TrustedClientIPMiddleware` ignores forwarded identity unless the TCP peer is
in operator-configured `TRUSTED_PROXY_CIDRS`. It walks X-Forwarded-For from
right to left through trusted hops, stopping at the first untrusted address.
It ignores CF-Connecting-IP for identity. Invalid, excessive or ambiguous
chains retain REMOTE_ADDR. Empty configuration preserves the socket peer.

Before enabling, establish the actual Cloudflare → Traefik → Gunicorn path.
Traefik must append the real peer or sanitize/replace incoming forwarded
headers. Configure the narrowest actual Traefik peer address and current
Cloudflare proxy ranges as appropriate. Do not trust 0.0.0.0/0, ::/0, the
entire Docker address space or arbitrary client-supplied Cloudflare headers.
Set the same configuration on API replicas; retain original peer information
for private operator diagnostics, never a public debug endpoint.

Staging acceptance must demonstrate:

- Two actual clients are identified separately behind the proxy and receive
  independent IP throttle budgets. Record addresses privately, not in PRs.
- Forged X-Forwarded-For/CF-Connecting-IP from the public Internet cannot choose
  an identity. An origin-bypass request is blocked by the origin ACL or retains
  the real untrusted client hop; it must not accept a forged leftmost prefix.
- WAF rules cover the actual ingress URL and reject oversized requests before
  expensive verification; rate rules distinguish the intended traffic classes.
- Invalid/stale signatures, changed bodies, payload collisions and concurrent
  duplicates remain correctly rejected/deduplicated after enabling edge rules.
- Re-run `deploy/egress/smoke_check.py` inside the actual worker after every
  deployment. Confirm public HTTPS through Squid, private/metadata/IPv6/ports
  denied, and direct Internet blocked. Keep the Coolify isolation hook.
- In production use `python deploy/egress/smoke_check.py --production`; it selects
  the production proxy and preserves the explicitly supported legacy custom-port
  policy. A direct-access failure is evidence to inspect the firewall, not an
  instruction to detach the external-database network.
- For production's external PostgreSQL topology, audit DB reachability and
  egress rules separately. Never detach production networks based on staging
  assumptions or open worker Internet access to repair DB connectivity.

Record deployment commit, private network inspection, WAF rule IDs/settings,
client identity tests, UTC timestamps and redacted PASS/FAIL results. No live
WAF or production firewall change is made by this feature branch.
