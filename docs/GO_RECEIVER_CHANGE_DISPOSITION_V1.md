# Receiver identity change: explicit disposition (backend draft)

This stacked draft depends on [#1179](https://github.com/quarj0/webhook-reliability-api/pull/1179).
It does not introduce an automatic reroute or change a real delivery.

An owner/admin with a current, authenticator-verified dashboard session can
read the receiver-change hold at:

    GET /control/v2/projects/{project}/destinations/{destination}/events/{event}/receiver-disposition/

The receipt identifies the exact event and logical destination, the current
projected receiver generation, and whether the wire contract and actions can
be verified. It does not contain the body, contract, credentials, URL or
receiver fingerprint. Rotating credentials at the same URL does not change
generation. Editing the receiver increments generation; editing it back does
not resurrect the earlier approval. A live lease, incomplete publication,
or an unproven wire contract is not presented as a retargetable delivery.

A request on the same URL uses an explicit action and confirmation. For
example:

    {"action":"retarget","confirm":"send_to_current_receiver","event_id":"<same UUID>","request_id":"<UUIDv4>","receiver_generation":42}

For discard, use `"action":"discard","confirm":"discard_accepted_event"`.
Use the same request ID and exact argument values to read the outcome if a
request times out. A valid new intent returns 202 **pending**, not a confirmed
delivery. A new disposition is never inferred from ordinary routing, a URL
edit, a receiver health request, a timeout, or an old request UUID.

## Disposition guarantees

- The existing commissioned configuration publisher locks and rechecks the
  workspace/project, owner/admin membership, verified authenticator and
  current dashboard session (including exact SAML scope), accepted receiver
  generation and identity before applying a pending intent. Intent
  authorization expires after five minutes. There is no new Go write route
  or signing credential. The Go database owner applies only the exact
  scoped pending operation with a bounded statement and lock budget.
- Retarget is allowed only on the same logical destination, with no live
  lease and no changed signing/auth contract. It resumes the original event
  and does not mutate the accepted body, ID, original provenance, retry
  snapshot, attempt count, or quota charge. A previously frozen wire
  contract is retained byte-for-byte. A compatible worker explicitly freezes
  even the default envelope before the first send; a missing legacy contract
  is never inferred from status or signing evidence. Without explicit proof,
  retarget is not available. The existing retry lifetime must allow another
  attempt. A no-live-lease check cannot cancel a request already transmitted
  by a previous worker.
- The independently confirmed discard ends a pending hold with
  `receiver_change_discarded`. It makes no new attempt, sends no payload,
  creates no charge or refund, and is excluded from automatic replay. An
  explicit later manual replay remains a separate accepted operation under
  existing authorization and billing rules.
- Go records an immutable action receipt in the same transaction as the
  disposition. Retries reconcile the existing receipt, never send twice.
  Earlier worker binaries that know about retry snapshots but do not
  understand receiver generations cannot claim these deliveries. Current
  workers recheck the verified generation, receiver identity and current
  lease immediately before sending.

Roll out the expanded schema and compatible workers before accepting
disposition requests, then prove the scoped publisher and restricted workers
in disposable dev. A held event with no original wire proof remains held
until a separately confirmed discard; no old-format retarget can be inferred.
The draft does not deploy, expose public Go mutations, change a frontend, or
expand billing.
