# Live dashboard integration — checkpoint 1

Source contracts: backend-dev at 44193c2a58d9d46542c1e0833806bfc155c72f3c; frontend-dev at 705a51102291c617968aa77a87a75eea488ed9bd.

The replacement dashboard is local preview state, not the earlier API-backed dashboard. This checkpoint introduces an authenticated, read-only Live route using the replacement visual styles; signed-in /dashboard requests redirect there. Anonymous preview behavior and /dashboard-test are retained for compatibility pending complete integration. This is not production promotion.

| Live section | Existing control v2 contract |
| --- | --- |
| Identity and membership | GET /control/v2/me/ |
| Production projects | GET /control/v2/projects/?environment=production |
| Overview | GET projects/{id}/usage/ and delivery-metrics/?days=1 |
| Delivery Inspector | GET projects/{id}/events/?page_size=25 (first page only) |
| Destinations | GET projects/{id}/destinations/ |
| API keys | GET projects/{id}/api-keys/ and api-keys/scopes/ |
| Billing | GET projects/{id}/usage/ (allowance only) |

Only projects explicitly returned as active production projects with matching authorized workspace membership are selectable. Server-side reads use the encrypted session cookie and no-store fetch, with a five-second bound. No real project information is stored in localStorage or seeded from mock records. Invalid or unavailable reads are surfaced explicitly. No mutation, checkout, issuance, replay, polling, customer portal, or Testing API activation is included. The scope catalog is informational; no client-side assumption about scope issuance.

Next steps: integrate existing authorized project/workspace mutation contracts, complete delivery/source/route/alert and support reads and actions, wire existing billing checkout only after authoritative contract verification, and add signed-session disposable backend fixture coverage before enabling broader navigation. Keep unsupported actions unconnected. Preserve the Testing preview and prevent cross-environment state. Do not promote to main as part of this checkpoint.

Verification: added unauthenticated Live-route gate regression. Typecheck, lint, signed-session integration testing and CI review remain required.
