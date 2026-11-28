# Conditional inbound routing (Go development contract)

A route may optionally include up to eight conditions in addition to its event pattern and existing reference match. All conditions on a route must match; matching routes are combined and duplicate destination IDs are removed. Conditions inspect authenticated JSON body fields after signature validation, never unsigned headers.

Example route configuration:

```json
{
  "event_pattern": "order.*",
  "destination": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  "conditions": [
    {"path": ["data", "status"], "operator": "equals", "value": "paid"},
    {"path": ["data", "reference"], "operator": "exists"}
  ]
}
```

Paths contain one to eight object keys, with at most 128 bytes per key. Arrays are not traversed. Equals matches an exact, case-sensitive JSON string (up to 512 bytes), without coercion; missing and null do not match a string. Exists matches a present field including explicit null. Unknown operators and invalid configurations are rejected. Existing routes without conditions behave unchanged.

This is a bounded Go evaluator, not a scripting language. The matched selection remains subject to existing fan-out limits, tenant destination authorization, provider receipt idempotency and quota accounting. Routing does not modify the signed provider payload.

Before customer exposure, implement versioned control-plane persistence and snapshot sync, permission-checked editing, preview and integration tests. All accepting runtimes must support the condition schema before publishing conditioned configurations; older runtimes could ignore unknown fields. Do not write conditioned configurations into production or advertise the feature yet. No regional deployment, runtime flag or billing change is included.
