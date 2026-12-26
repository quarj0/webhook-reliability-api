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
cleared by an authorized owner. Rule PUT revalidates the exact calling
credential, expiry/revocation, current MFA policy and bound SAML trust after
acquiring the mutation's scope/rule locks. The recipient user lock serializes
with verified email change and session revocation; incompatible lock order
is handled by denying the stale/busy mutation or observation, not waiting
with inverted locks. No customer workspace allowlist or service
feature toggle is used. HTTP receipt and queue semantics do not represent
polling-stream acknowledgments.

Kinds and customer-chosen integer units:

- `failure_rate_bps`: actual failed-delivery sample rate in basis points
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
produce a false recovery or reuse historical evidence. The authority stamp
is a domain-separated keyed digest incorporating the current verified
recipient and its existing password/session-auth generation. The verified
email confirmation rotates that generation even if the previous address is
later restored. The owner identity is locked during evaluation; no address,
password or auth hash is persisted in incident evidence. Occurrence rows are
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
