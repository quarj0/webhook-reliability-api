# Frozen destination retry policies (Release 3 backend draft)

This stacked draft depends on the destination circuit/rate policy contract in
[#1171](https://github.com/quarj0/webhook-reliability-api/pull/1171). It changes
only the backend; publishing a draft does not activate it.

On the existing conditional `GET/PUT /control/v2/projects/{project_id}/destinations/{destination_id}/delivery-policy/`
contract, `retry` is independently nullable (inherit), a selected preset, or
an exact custom policy. Example, not a commercial default:

```json
{"version":1,"concurrency":null,"rate":null,"retry":{"mode":"custom","delays_seconds":[30,120,600],"max_attempts":4,"max_age_seconds":3600}}
```

- `{"mode":"standard"}` uses the existing standard 30s, 2m, 10m, 1h, 6h
  schedule, up to six total attempts. Inherited new managed destinations
  start with this policy. Standard and extended do not accept custom fields.
- `{"mode":"extended"}` repeats the 6-hour delay at the tail, up to 32
  attempts and seven days. A legacy event with no new snapshot keeps the
  R2 profile as previously configured; do not change that legacy profile
  during rollout.
- `custom` contains 1–31 positive, nondecreasing delays, each no greater than
  24 hours. Attempts equal delays plus one and the age covers the full
  unjittered schedule, up to seven days. These are engineering limits; no
  different plan allowances or extra retry fees are introduced.
- Validation is strict and repeatable in the input and publication paths.
  Preserve `If-Match` behavior; once an explicit retry option exists, an older
  request which omits it cannot accidentally erase it. Clearing it is an
  explicit null. The same scoped projection receipt differentiates desired
  from effective.

## Durable acceptance and ownership

The snapshot, its effective input revision and a private receiver digest are
sealed on the **event row** inside durable acceptance. This deliberately
does not rely on an outbox-only field: an admitted credit-held event initially
has no outbox row and same-ID recovery can delete/recreate the outbox. Go's
lease claim reads the immutable original event columns. Direct, grouped,
multi-destination, source and negotiated held admission share this guarantee.
Funding does not reevaluate retry policy or the receiver. Manual replay is a
separate accepted event linked to the old event: it uses current policy and
normal existing admission accounting. Non-HTTP destinations have no outbound
HTTP retry policy. Snapshots/digests are not client-visible or signed payload
metadata. Additional held storage counts only against the existing physical
capacity, never a charged unit.

The existing project/destination/lease fences still apply. A mismatched
receiver is held durably for explicit disposition, never silently redirected;
clearing or changing a retry policy affects only new acceptance. The final
pre-I/O check reuses authoritative PostgreSQL time and exact lease/current
receiver. A retry that can no longer occur within its age or count budget
does not create a delivery-attempt record, a network sample or a billing
event. Do not shorten a valid larger Retry-After to fit an age limit. A
never-attempted accepted event held up by infrastructure stays durable and
can still make its first attempt. Real receiver failures and locally denied
dispatches remain distinct. A same-ID recovery retains the original age and
attempt bounds; manual replay requires explicit authorization.

## Rollout and review gates

Expand schema and grants, deploy compatible workers, and then allow the
existing publisher to project receiver identities and settings. An older
worker cannot claim snapshotted rows even if the live preferred policy is
later cleared. Roll back only to a compatible worker set; otherwise defer
durably and forward-fix. No customer allowlist, manual feature switch or new
fee is required. Before real rollout, compose with the independent lease,
fairness and delivery-timing work, verify worker role grants and reviewed
same-ID recovery functions on the disposable fleet, and run diverse
open-loop capacity checks. Nothing here changes the live site.
