# Customer-owned portal hostnames (review-only)

## Commercial scope

All paid plans retain the brand name, accent and logo capabilities. One
customer-owned portal subdomain is included in Team and approved Custom.
Active Flex requires a separately authoritative, time-bounded hosting
entitlement. Approved grant periods are immutable and revocation is one-way;
a future renewal/payment authority must issue a new grant with fresh hostname
proof, not edit an old paid period. The proposed $5/year Flex price is advisory; this change does
not quote, collect, automatically renew, or grant a payment. Free has the
standard branded portal only. No domain registration is included. A hostname
is workspace-scoped, not a dashboard domain or separate billing workspace.

Cloudflare for SaaS currently includes 100 hostnames and charges $0.10 per
additional hostname/month; pending hostnames count until deleted. See
[plans](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans/)
and [quotas](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/quotas-and-billing/).
The reconciler defaults to a global cap of 100, including uncertain
reservations; raising that cap requires an independently approved provider
cost budget. There is no per-workspace enablement switch.

## API and lifecycle

Use the existing owner-authorized Production-project control API:

* GET/POST/DELETE `/control/v2/projects/{project_id}/portal/domain/`.
  POST accepts only `{"hostname":"portal.example.com"}`; repeat the same
  request to recover its proof instructions. One pending/active claim per
  workspace. DELETE requests asynchronous removal; another name cannot be
  provisioned until remote deletion is confirmed.
* POST `/control/v2/projects/{project_id}/portal/domain/verify/` expedites
  reconciliation; it never asserts success or calls the provider directly.
* An exact public FQDN subdomain is mandatory. No root domains, IPs,
  wildcards, Hookstride-owned hosts, or private suffixes. The response
  contains a direct DNS-only CNAME to the commissioned Hookstride target
  and a unique TXT value under `_hookstride-portal.<hostname>`. Both
  records must remain present. DNS proof is checked before allocation
  and periodically thereafter.
* Cloudflare hostname and certificate must both report active, no custom
  upstream override; proof verification and readiness have a bounded
  10-minute lease. Sweep due rows every two minutes (bounded batches).
  Missing certificates, expired lease, DNS ambiguity, or provider failure
  fail closed; temporary DNS outages suspend access rather than delete
  immediately. Unverified claims expire after 48 hours.
* The worker commits a create intent before sending one provider POST.
  Unknown outcomes are resolved by exact provider lookup, never blind POST
  retries. Preexisting external hostnames are never adopted or deleted.
  Provider deletion must be confirmed before freeing a reservation.
  Uncertain absent creates retain their budget until settled and explicitly
  confirmed by an operator. Downgrade, revoked commercial authority, loss
  of DNS ownership and account deletion invalidate the route. Retired
  managed hostname generations cannot be reused by earlier credentials.
* Existing merchant portal session issuance can target the exact active
  custom hostname. Tokens remain bound to exact account, project,
  configured origin, hostname generation and permissions; no account
  dashboard or merchant control routes through this host. Ordinary
  merchant origins retain their previous behavior. No credentials in URL
  or shared cookie domain.

## Commissioning prerequisites (not performed)

Provision an exclusive Cloudflare for SaaS zone and fixed SaaS target,
dedicated Worker fallback, and DNS/certificate policy following
[Cloudflare's onboarding](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/start/common-api-calls/)
and [Worker origin configuration](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/start/advanced-settings/worker-as-origin/).
The adapter uses the fixed Cloudflare API base and exact hostname lookups.
Use a narrowly scoped token for this zone only, with the custom hostname
permissions; never give it to the API/web process. No independent external
creation/mutation in the managed zone. The provider zone must not change
while managed hostnames exist. No arbitrary origin overrides.
Set `HOOKSTRIDE_PORTAL_DOMAIN_TARGET` to the dedicated public subdomain
under hookstride.com and `HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY` to a dedicated
random 32-byte key encoded as 64 hex characters. Configure only the
operator reconciler with `HOOKSTRIDE_PORTAL_DOMAIN_ZONE_ID`,
`HOOKSTRIDE_PORTAL_DOMAIN_API_TOKEN` and an approved
`HOOKSTRIDE_PORTAL_DOMAIN_PROVIDER_CAP` (default 100).
The dedicated Worker uses the same secret as `PORTAL_EDGE_HMAC_KEY`
and pinned `PORTAL_API_ORIGIN`; never attach it to the dashboard.
Deploy a separate user-designed portal frontend on this edge only after
review. This draft contains the API Worker contract, not the frontend or
a deployed TLS origin. The Worker signs exact HTTPS host, method, path,
query, time, bearer digest and body digest; Django checks the signature,
origin and current entitlement on every portal request. No dashboard,
login, arbitrary proxying or cross-domain cookies. Dedicated key
rotation, origin protection, HTTPS SNI, certificate issuance/renewal
and revocation, actual DNS, CAA, teardown and traffic limits require
a disposable real commissioning rehearsal before production.

Run the isolated operator command after approval:
`python manage.py reconcile_portal_domains --limit 50`.
Only an operator may use `--confirm-absent <claim-id>`, after the
settlement interval and exact provider absence checks. A production job,
provider setup, custom hostname UI and the actual payment entitlement
authority are explicitly outside this review-only change.
Tests use real disposable PostgreSQL and a fake provider; never call
live Cloudflare or bill money.
