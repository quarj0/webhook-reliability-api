# Go dead-letter recovery

Development API contract; do not advertise as available on the production API until the gateway and runtime rollout are verified.

The dead-letter view uses existing durable terminal failed events. It does not create a second payload store or extend the existing retention period. Automatic retry and infrastructure deferral remain unchanged. Pending and in-flight events are not dead letters.

## List terminal failures

`GET /api/v1/events/dead-letter/?limit=50&offset=0`

Use the existing project history authorization and filters (destination, event type, source, date, HTTP status and search). The server always forces status=failed, even if a caller supplies another status. Results and pagination use the existing event-list response; payloads are not included.

## Replay a selection

`POST /api/v1/events/bulk-replay/`

Supply a project API key and a nonempty Idempotency-Key header. Body:

```json
{"event_ids":["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"]}
```

Select 1–25 distinct terminal event IDs (delivered or failed). Invalid selections are rejected before any write. Each replay uses the same transactional acceptance and quota path as single replay. Each newly accepted replay spends one event unit; duplicates spend none. The original event remains unchanged. A batch is not atomic: inspect each item in the HTTP 200 response.

```json
{"results":[{"source_event_id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","event_id":"cccccccc-cccc-cccc-cccc-cccccccccccc","status":201},{"source_event_id":"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb","status":404,"code":"EVENT_NOT_FOUND"}]}
```

Per-item 201 indicates a new replay; 200 indicates a prior accepted replay. A 404 covers unknown and foreign IDs; 409 covers nonterminal events or conflicting idempotency; 429 indicates quota exhaustion. 503 means acceptance could not be confirmed. Retry unconfirmed items with the same Idempotency-Key. Keys are scoped to the source event, including when using the single replay endpoint; an overlapping selection with the same key will not charge again within the existing receipt lifetime. Use a new key only for an intentional additional replay.

The Go runtime applies its existing bounded request deadline. Deployment-specific ingress routing and dashboard integration are separate release steps. No changes to retention, worker scheduling, data residency or production configuration are included.
