# Default-on feature rollout

Finished features should be usable by eligible customers without an operator
enabling them per workspace. Keep plan eligibility, permissions and customer
consent separate from temporary rollout switches. An emergency rollback
override must not be required for normal operation.

| Area | Default-on release requirement |
| ---- | -------------------------------- |
| Support inbox | The dev and staging manifests make it available by default. Customers still explicitly choose it when opening a ticket. Email-only tickets remain supported. |
| Notification channels | Dev defaults follow the plan policy: Slack for Flex and Team; signed custom webhooks for Team. Eligibility still requires encrypted channel configuration, the filtered egress proxy, and the project owner explicitly selecting the channel. `off` remains an emergency per-channel override. Production is unchanged. |
| Destination reachability | The Go probe needs a reachable private service and a project-scoped read key. The current release ties this to the staging Go history pilot. Making it generally available requires provisioning probe credentials for eligible projects without changing their delivery-history backend. Keep SSRF defenses and rate limits. |
| Inbound, typed routes and Go payload transforms | Enable after a matched Django, config-sync and Go rollout. Ingress requires a working egress guard and valid encryption key; don't mark Go-only support available to projects that still use the old runtime. |
| Commercial plans and Flex | Preserve plan eligibility and checkout quote verification. Test new pricing with sandbox payment credentials; reconcile old reservations before a catalog change. No test switch should change a live charge. |
| Local preview and account erasure | Local forwarding preview is separate from ordinary HTTPS delivery. Erasure requires the commissioned journal and restore workflow. These are not substitutes for a general availability toggle. |

Test these from a normal eligible account against the actual running
deployment. Prepare code under the staging deploy fence; don't lift it
until the independent continuity rehearsal is complete.
