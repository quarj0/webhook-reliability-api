# Isolated Testing workspace runtime (review-only)

This source port depends on the exact dormant 48-migration schema and regular
authentication/public actor identity. It does not commission a Go Testing
worker, real delivery, native provider activation, SAML/CLI credential, Custom
or versioned billing. Testing is a separate persisted resource namespace; API
responses and local simulated metadata explicitly say no network delivery.

No product deployment switch is added. The project/resource/route capacities
use the current legacy workspace plan, while source connection counts are not
a commercial plan cap (the bounded inventory remains a safety limit). Free
dashboard users can run keyless local simulations; separate synthetic key
issuance/use requires an actual paid plan, exact audience and scopes. Revocation
always remains available. The supported provider selector comes only from
existing source setup and the legacy verifier choices, not the public catalog.
Testing event/recovery metadata expires at exactly 48 hours and is independently
purged by an unconditional bounded minute scheduler task.

The explicit scheduler addition changes config/settings.py, a deliberately
protected host classifier path. Do not merge or activate this runtime until
the exact reviewed scheduler compatibility, deployed prerequisite schema and
owner-approved rollout path are verified. This is not authority to widen the
classifier for arbitrary settings. Durable Studio configuration is an additional encrypted, revision-fenced
preference only (separate Testing and Production actor/environment AAD). A
saved draft is not a delivery or quota change. Real Production keyless dispatch
and actual managed Testing network delivery remain separate runtime contracts.
