# Go inbound payload transformations

Development-only contract. The signed provider payload is authenticated and routed before projection. A source can optionally configure a projection per matching destination. Destinations without a projection receive the original payload.

Example source configuration fragment:

```json
{
  "transforms": {
    "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa": [
      {"from": "id", "to": "event_id"},
      {"from": "data", "to": "order"}
    ]
  }
}
```

This is a top-level allowlist and rename mechanism, not executable code. Missing fields are omitted, explicit null and other JSON types are preserved. Each destination is configured independently, and duplicate input/output keys are rejected. Each projection selects 1–32 unique fields; key lengths and the final encoded payload are bounded. The transformed payload is stored in the original event/outbox transaction (including the batched single-destination path), not recalculated during delivery. Retries and manual replays therefore use the retained payload. The original provider fingerprint and receipt semantics are unchanged.

No arbitrary scripts, network requests, secret substitution, nested field projection or custom expressions are supported. This feature does not guarantee complete sensitive-data removal when selected fields contain nested objects.

Customer exposure requires versioned control-plane storage, validated configuration editing, snapshot synchronization, preview, and a compatible rollout across all accepting runtimes. Old runtimes must not silently ignore projection configuration. Do not enable customer configurations or advertise availability until these gates pass. No new region or infrastructure is provisioned.
