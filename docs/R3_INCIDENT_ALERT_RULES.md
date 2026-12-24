# R3 incident rule configuration and evaluation contract

This draft provides typed, explicitly configured rule preferences and a durable
non-sending evaluation kernel. It is not an automatic external notification
rollout. No default alert threshold, price or new plan entitlement is assumed.

Canonical v2 paths:

- GET `/control/v2/projects/{project}/destinations/{destination}/incident-alert-rules/`
- GET and PUT `/control/v2/projects/{project}/destinations/{destination}/incident-alert-rules/{kind}/`

Only current verified workspace owners managing the exact Production HTTP
destination can configure a rule. Existing project access, active verified
alert recipient and plan-eligible configured channel checks determine whether
the owner may enable a preference; a disabled/paused preference can always be
cleared by an authorized owner. No customer workspace allowlist or service
feature toggle is used. HTTP receipt and queue semantics do not represent
polling-stream acknowledgments.

Kinds and customer-chosen integer units:

- `failure_rate_bps`: non-2xx confirmed final HTTP responses / all confirmed final HTTP responses in the exact attempt-completion window, floored in basis points (not all event failures or transport outages)
- `backlog_depth`: queued delivery count
- `backlog_age_seconds`: oldest queued delivery age in seconds
- `receiver_p95_ms`: measured receiver response latency, excluding queue time

PUT provides exactly `enabled`, `expected_revision` (0 to create),
`enter_threshold`, `exit_threshold`, `window_seconds`, `min_samples`,
`open_windows`, and `close_windows`. Bounds are engineering representation
and sustained-window constraints, **not** commercial defaults: enter greater
than exit, windows of 1–60 whole minutes, 1–1,000,000 samples, 2–24 consecutive
windows, and representable nonnegative integer units (0–10,000 bps for rate).
Stale revision returns 409; an unchanged exact revision does not increment.

A response explicitly reports `dispatch_state: configuration_only`. There is
no public observation input or external sender. The future authenticated Go
adapter must validate project, destination, environment, generation and
closed-window evidence before constructing the internal VerifiedIncidentWindow.
The evaluator locks scope, current owner/alert preference, rule and cursor;
rejects stale, foreign, overlapping or repeated windows; resets a streak on
absent windows or insufficient samples; and only opens/closes after the
customer's consecutive high/low observations. A low sample cannot close an
incident. Changes to rule, recipient, opt-in, or channel revision cannot
produce a false recovery or reuse historical evidence. Occurrence rows are
idempotent by exact rule, revision, generation and phase. They are not an
outbox, delivery receipt, charge, or paid notification. Each occurrence retains the exact opaque owner/preference/channel-authority stamp so future dispatch cannot use a replacement channel. Additive tables use uniform Django ORM CASCADE and a narrow PostgreSQL migration that verifies and replaces only their exact foreign-key actions with database CASCADE. Old-image owner/destination/project erasure therefore remains compatible; no existing project or endpoint relationship is changed. Before any future
dispatch the existing verified recipient, channel revision, entitlement,
workspace/project notification reservation and retry checks must be repeated,
and provider failure must stay outside customer-event evaluation.

Quota crossing logic is a pure, non-sending function. It requires the exact
workspace and settled grant/period identifier, fresh complete net consumption,
known positive grant limit, and explicitly supplied integer percentage
thresholds; reservations, checkout quotes, incomplete or stale observations
must not be supplied as settled spend. A threshold is seen once per exact
grant/period, not again after replenishment or refund. The future adapter must
prove current complete settled usage and retain the state; there is no
end-to-end quota notification or automatic purchase. No commercial threshold
is configured by this draft.


## Private committed-attempt observation adapter

The internal-only canonical history route
`GET /internal/v2/history/destinations/{destination}/incident-observation/?end=...&window_seconds=...`
requires the existing exact-project private dashboard capability; neither
public aliases nor customer project API keys can access it. End is the canonical
UTC Unix-second boundary; a requested 1–60 minute window must align exactly,
close at least 30 seconds before the database snapshot (conservative settlement
lag above the normal delivery result transaction timeout), remain within
current log retention and be at most two window lengths old. This is actual
committed evidence visible in the database snapshot, not a guarantee about
unusual later commits. The authorized current HTTP destination and project
configuration lease are mandatory. Scope before all measurement; both event
candidates and per-event/overall attempt reads are bounded. Any cap exceeded
returns unavailable rather than a biased partial ratio.

The private receipt reports a fixed `http_response_attempt_outcomes_v1` kind,
exact project/destination, UTC bounds, actual DB observation and serve time,
freshness and completion, actual HTTP response denominator, non-2xx response
count, measured receiver response sample count, and p95 microseconds **only**
when every confirmed HTTP response has valid measured receiver duration.
Unconfirmed transport failures and policy/infrastructure deferrals have no
HTTP response and are not part of this denominator; the existing circuit
notices retain those semantics separately. Empty denominator and missing
latency stay null. Current queue gauges cannot prove an earlier closed-window
queue depth/age, so backlog rules have no observation adapter until prospective
boundary capture exists.

The internal Django adapter validates the exact receipt, duplicate JSON
fields, fresh scope, bounds, known observation kind and complete counts. It
reads only already enabled, verified owner/configured-channel rules, and
revalidates authorization and revision in the locked evaluator after reading.
The separate non-sending scheduler records only logical transitions, not
delivery or charge receipts. No public observation POST, provider sends or
notification billing is wired. Future dispatch must bind each typed incident
outbox to the exact occurrence and still-current rule, owner, recipient,
channel generation and eligibility, reuse scoped notification reservation
authority after explicit opt-in, and keep transport failure independent of
event evaluation. Historical backlog measurement, settled quota observations
and separately approved dispatch policy remain release dependencies.

## Bounded scheduled observation (review-only)

The ordinary Celery beat runs a non-sending observation task every ten seconds.
Existing operational database-idle maintenance cadence is preserved (the idle
profile cannot promise short-window coverage). No workspace, plan pilot or
new global feature setting enables this task. It selects
at most 64 oldest-due supported rules per tick, stops starting claims after
eight seconds, and uses a short 45-second expiring database claim. A partial
due index covers only enabled failure-rate and receiver-p95 rules. Each
candidate has exact primary-key project/destination eligibility checks before
the existing adapter's own locked authorization and narrow private Go read.
Both adapter and evaluator check the scheduling token and rule revision; rule
edits invalidate the token, and old writers preserve the due field's database
default. No database lock spans the read. The evaluator's unique occurrence
and window cursor still provide idempotence.

Only fully post-configuration aligned windows are considered. The existing
30-second settlement lag and freshness/denominator/candidate limits still
apply. An unavailable or invalid receipt is retried without advancing the
observation cursor and older-due peers can progress. A crashed claimant can
be reclaimed after expiry; a late claimant cannot evaluate or reschedule a
replaced claim. Actual wall time and receipt age are checked again after
taking the rule lock, so database contention cannot reuse stale evidence or
an expired but not yet replaced claim. Missing windows reset consecutive streaks, not produce
invented zeroes; the bounded tick is not a promise that any offered number
of rules meets its cadence. Measure capacity and add time/tenant-aware
backpressure if required before advertising a window SLA. No notification
reservation, mail, external provider call, checkout, paid activation, or
billing mutation occurs. Rule API continues to report `configuration_only`
for **dispatch** even when observations run.
