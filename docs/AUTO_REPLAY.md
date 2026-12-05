# Automatic webhook replay

Automatic replay is off by default. The Control API destination response includes `auto_replay_available` and `auto_replay_enabled`. Enable it with the regular destination PATCH where managed Go delivery is available.

- Normal retries handle temporary errors first. Only an exhausted receiver HTTP 5xx can qualify. Authentication and configuration errors, other receiver statuses and ambiguous transport failures do not qualify.
- Hookstride waits for a later real delivery to receive a 2xx from the same receiver configuration. It does not send test payloads or assume a receiver has a health endpoint. Without a successful delivery, use manual replay.
- Hookstride queues at most one automatic replay per destination at a time. It allows one additional logical attempt per eligible event within 24 hours after failure and honors Retry-After. A successful replay can advance the backlog; a failed replay does not.
- Replay keeps the original signed ID, frozen payload format and attempt history, with `auto_replayed_at` marking scheduling. It does not consume another event allowance unit. Continue deduplicating webhook requests by ID because delivery remains at least once.
- A manual replay and an automatic replay cannot claim the same source concurrently. Disabling the setting or materially changing the receiver configuration invalidates work for the previous policy. Opt-in is not retroactive.

Apply the additive Go `init-schema` update and Django migrations before deploying the new binaries.
