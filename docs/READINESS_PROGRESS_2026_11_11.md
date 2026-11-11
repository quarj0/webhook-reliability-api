# Reliability, billing display and dashboard progress — 2026-11-11

Production inbound remains default-off. This change prepares further gates;
it does not establish an SLA, sustained maximum capacity or completed launch.

## Implemented and checked locally

- Destination HMAC keys use row/project-bound AES-256-GCM wrapping, a versioned
  deployment keyring, explicit scoped backfill/rotation and a guarded rollback.
  Missing keys pause sending without consuming a receiver attempt; queue
  metrics expose blocked credentials. Actual rollout requires operator secrets.
- Opt-in trusted-proxy chain resolution ignores untrusted forwarded headers.
  Actual edge topology/WAF checks remain required before configuring trust.
- Ghana sees GHS, euro-area visitors EUR, other/unknown locations USD. Users
  can override the display currency. USD/EUR values are dated estimates from
  a bounded free public rate feed, with exact settlement amounts alongside.
  Missing/stale/invalid rates fall back to exact GHS. Existing payment and
  refund history retain their actual currency. Checkout still submits only the
  plan code and confirms the exact settlement amount; bank rates/fees can differ.
- The project overview shows current queue counts, oldest ready wait,
  interrupted attempts, recovered deliveries and terminal results. Failed live
  refreshes preserve the last snapshot and explicitly mark updates unavailable.
  Delivery success is distinguished from service uptime.
- Long names/URLs wrap inside workspace tracks and sidebar identity; tablet
  public navigation wraps. Shared Django/React workspace styles stay synced.
  Currency controls and queue health remain usable at 320–1440px, both themes.
- Production frontend source configuration retains the existing monitor report
  binding; production deployment is a separate action. Dev is not labeled with
  production availability history.

## Already deployed monitoring endpoints

- `https://hookstride-reliability-monitor.addochris993.workers.dev/fresh`
  returns 200 for persisted observations within 15 minutes, otherwise 503,
  without collecting on reads. Real deployment and uncached 200 were checked.
- `https://hookstride-monitor-canary.addochris993.workers.dev/health` returns
  200; `/fail` returns 503. These isolated read-only targets let an operator
  test detection/recovery without stopping any application service.
- Better Stack is the selected independent provider for production and staging
  alert acceptance, recipient `notifications@hookstride.com`. No paid plan,
  account integration or notification receipt is assumed. Follow
  [the setup and alert drill](MONITORING_SETUP.md).

The source changes have not yet been deployed to the staging API/frontend.
The earlier deployed staging workload evidence is recorded separately in
[the 400-event result](../ops/reliability/evidence/staging-deployed-2026-11-11.json):
400 verified confirmations, no observed HTTP failures, 5.594 confirmations/sec
including generation/polling/drain and 3.879s API p95. This finite workload
is **not** a sustained production capacity claim. It predates this key rollout.

A subsequent [ten-minute signed staging soak](../ops/reliability/evidence/staging-soak-2026-11-11.json)
confirmed all 120 events over 600 seconds at 0.2 offered events/sec, with no
observed admission failures or missing confirmations. This is low-rate
continuity evidence against the previously deployed staging revision, not
high-volume capacity or validation of the new encrypted-key rollout.

## Remaining environment and time gates

| Gate | Next evidence needed |
| --- | --- |
| Encryption rollout | Private keyring on every staging service, compatible fleet, all-project backfill, strict reads, fresh HMAC-verified live delivery |
| Production credential recovery | Actual scheduled backups and separately held keyring restored in an isolated environment; business-approved RPO/RTO |
| Independent alerts | Better Stack monitor IDs/interval/regions and real incident + recovery mail receipt/acknowledgement; separate silence drill |
| WAF/client identity | Actual proxy chain and origin ACL, spoofed-header tests, separate-client throttle tests and enabled WAF rules |
| Production worker isolation | Real production topology/firewall evidence, including external DB reachability; staging network repairs do not certify production |
| Sustained capacity | Longer controlled staging soak, duplicates/fan-out, connection/queue/backlog observations and reconciliation before escalating |
| Availability | Continued 1/7/30-day observation with adequate whole-window coverage; no invented history |
| Public inbound launch | Independent security review and recorded release approval after the above checks |

The available Cloudflare credential returned no `hookstride.com` zone, so this
session cannot verify or change that zone's WAF rules. It can manage the owned
monitor Workers in the already confirmed account. Production services, database
volumes, payment settings and public inbound activation were not changed.

See [key operations](SIGNING_KEY_OPERATIONS.md) and
[edge validation](EDGE_VALIDATION.md) for exact rollout requirements.
