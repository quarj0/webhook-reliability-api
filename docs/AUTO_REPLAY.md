# Automatic webhook replay

The intended default for **eligible Flex and Team destinations** is on, without a developer feature flag. An explicit customer Off always wins. The destination response distinguishes `auto_replay_available` (plan plus commissioned runtime) from `auto_replay_enabled` (effective setting). Use the normal destination PATCH to opt out or turn it back on where available.

The currently supported Go sync pilot rejects paid workspaces. Automatic replay for Flex and Team is therefore not currently available through that pilot; these preference semantics do not commission paid Go intake. Do not advertise a live paid-plan rollout until the paid, scoped worker and admission handoff is complete. Pre-change destinations that lacked an enrollment epoch stay off: old data cannot distinguish an explicit customer Off from an untouched destination.

- Normal retries handle temporary errors first. Only an exhausted receiver HTTP 5xx can qualify. Authentication and configuration errors, other receiver statuses and ambiguous transport failures do not qualify.
- A new or changed eligibility policy does not replay historical deliveries. Only events originally admitted from the time the policy goes live can enter automatic recovery, even if an older event fails later.
- Hookstride waits for a later real delivery to receive a 2xx from the same receiver configuration. It does not send test payloads or assume a receiver has a health endpoint. Without a successful delivery, use manual replay.
- Hookstride queues at most one automatic replay per destination at a time. It allows one additional logical attempt per eligible event within 24 hours after failure and honors Retry-After. A successful replay can advance the backlog; a failed replay does not.
- Replay keeps the original signed ID, frozen payload format and attempt history, with `auto_replayed_at` marking scheduling. It does not consume another event allowance unit. Continue deduplicating webhook requests by ID because delivery remains at least once.
- A manual replay and an automatic replay cannot claim the same source concurrently. Disabling the setting or materially changing the receiver configuration invalidates work for the previous policy. Opt-in is not retroactive.

## Staging rollout

1. Apply Django migrations `webhooks.0014_endpoint_auto_replay_epoch` and
   `webhooks.0015_endpoint_auto_replay_preference` **before**
   starting the new Go configuration sync. The sync's read-only Django source
   role needs only SELECT on `webhooks_endpoint`. Table-level SELECT covers
   the new columns. If an installation grants SELECT per column, confirm it can also read
   `auto_replay_epoch` and `auto_replay_preference`; no source write privilege is needed.
2. Run the Go build's additive `init-schema` before starting the new API or
   worker. In both app-repo Go staging Compose variants, PostgreSQL bootstraps
   `hookstride_go` and the provisioner and worker connect as that same owner.
   This schema update adds the replay-policy activation timestamp before
   config sync writes it. A pre-upgrade sync writer that overwrites the encrypted row
   without refreshing the policy binding cannot authorize automatic replay.
   No additional staging Go grants are required. If a deployment substitutes
   a restricted worker role, check its existing permissions on
   `hookstride_data.delivery_outbox`: auto-replay also inserts a row there.
3. Wait for successful configuration sync and verify no ineligible project
   has an active replay policy. Hosted Flex and Team acceptance remains blocked on
   the paid, commissioned Go worker and admission rollout. The standard staging release deploys the Django app first,
   then the Go app; the worker starts after the Go schema provisioner and
   config sync succeed. For a manual or split rollout, preserve that order.
