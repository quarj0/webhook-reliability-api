# Account deletion

Expose **Delete account** in dashboard account settings after the purge can
complete across Django, Go, and backups. Account settings should identify the
signed-in user, the workspaces that will be deleted, and any workspaces that
require an ownership transfer before deletion.

## Email and browser verification

1. Require a recently verified session and the user's existing MFA where
   configured. Generate a random, short-lived, single-use token. Store its
   digest with the user ID, requesting session ID, and a digest of a random
   browser nonce. Set the nonce as a secure, HttpOnly, same-origin cookie.
2. Send the link to the verified email already on the account. Use the trusted
   application origin and put the token in the URL fragment to keep it out of
   HTTP requests and access logs. The link opens a confirmation screen. Email
   previews and GET requests perform no deletion.
3. The confirmation POST requires the original active session, nonce cookie,
   valid token and a same-origin request. It denies a different browser
   profile, an expired or revoked session, or a used token. This proves
   possession of the initiating browser session. It cannot attest to physical
   hardware identity.
4. Consume the token and record the deletion request in one transaction.
   Concurrent confirmations must enqueue at most one purge. Apply rate limits
   to requests and confirmation failures. Invalidate older requests when a
   new link is issued.

## Scope and execution

Proposed ownership rule: purge the user's identity, credentials, sessions,
and MFA records. Purge personal workspaces where they are the only member.
Remove their membership from workspaces with another owner. If they are the
last owner of a workspace with other members, require an ownership transfer
or a separate explicit workspace deletion. Display the exact scope before
confirmation.

Revoke access and stop acceptance in both runtimes before the purge. Block
configuration refresh from reintroducing the project while deletion is in
progress. Allow in-flight attempts to terminate before deleting their state.
Run the purge as durable, retryable work with one deletion state per account.
Confirm completion only after every store has acknowledged its part.

- Django: remove owned projects, keys, destinations, incoming sources, routing
  and deduplication data, delivery history, alerts, and usage within the
  confirmed scope. Handle protected relations in dependency order. Review
  subscriptions, payments, refunds and audits for retention requirements.
  Nulling a foreign key alone does not erase support content or personal data.
- Go: erase leased and queued work, attempts, events, receipts, usage, keys,
  encrypted destinations and project configuration. The independent config
  database needs a separate acknowledgement. Its rows do not follow Django
  cascades.
- External stores: inventory email, billing processor, telemetry and backups.
  Review the retention schedule and privacy copy before exposing deletion.
  Existing encrypted database backups can still contain historical records.
  A restore procedure must reapply deletions before database access resumes.
  If the product requires immediate irrecoverability even from retained
  snapshots, add account-scoped cryptographic erasure or another verified
  mechanism before making that promise.

Verify wrong user, wrong browser profile, expired link, email preview,
concurrent confirmation, revoke during deletion, shared workspace isolation,
partial failures across the two databases, failed worker retries, and backup
restore without account resurrection.
