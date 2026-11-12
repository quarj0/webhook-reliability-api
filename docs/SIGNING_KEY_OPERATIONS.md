# Outbound destination signing-key encryption rollout

New destination keys are wrapped with AES-256-GCM using a deployment keyring.
Associated data binds ciphertext to both project and destination UUIDs. The
receiver's HMAC key stays unchanged during wrapping-key rotation/backfill.
The deployment keyring must live outside the database and container image.
Losing all copies makes those receiver keys unrecoverable.

## Provision privately before deployment

Set `WEBHOOK_SIGNING_KEYS` to a JSON object mapping a short key ID to a
URL-safe base64-encoded **32 random bytes**, with
`WEBHOOK_SIGNING_ACTIVE_KEY_ID` selecting that ID (default `k1`). Generate
with a password manager or secret-management command and save directly in
Coolify's private environment editor for **API, worker, beat and migrate**. Never put
the JSON value in chat, a PR, shell history, logs or source control.
Keep an access-controlled recovery copy separate from DB backups. Do not use
Django's `SECRET_KEY` or the ingress encryption key for this purpose.

The Compose placeholder is optional for a compatible rolling upgrade; default
encrypted writes **require a keyring at runtime**. Production system checks
fail without it. Test fixture keys exist only in tests/CI; there is no runtime
fallback key.

The value must be the complete JSON object, including double quotes around
both the key ID and its base64 value. A nonempty variable alone does not prove
it is valid. If startup reports `webhooks.E012`, privately validate JSON syntax,
the selected key ID and the decoded 32-byte length. Correct the saved value;
do not generate a replacement for an existing key ID or paste keys into logs.

## Fleet compatibility and cutover

1. Back up the database and provision/test recovery of the keyring.
2. If old and new binaries will run together, explicitly set
   `WEBHOOK_SIGNING_WRITE_MODE=legacy` and
   `WEBHOOK_SIGNING_ALLOW_PLAINTEXT=1` during the initial upgrade. Upgrade
   **every API and worker reader** before any ciphertext-only writes/backfill.
   Do not call this intermediate phase encrypted-at-rest readiness.
3. Set `WEBHOOK_SIGNING_WRITE_MODE=encrypted` everywhere and restart the fleet.
   For a stop-before-start staging upgrade this can be the initial mode.
4. Inspect counts, then explicitly backfill:

   ```sh
   python manage.py protect_signing_secrets
   python manage.py protect_signing_secrets --all-projects --execute
   python manage.py protect_signing_secrets
   ```

   `--project <uuid>` restricts a staging rehearsal. Execution requires an
   explicit scope and preflights every selected key before changing rows.
   Writes lock each batch and clear legacy plaintext with the new ciphertext
   atomically. No key is printed. Repair invalid rows/keyring before retrying.
5. Require `legacy_rows=0`, `invalid_rows=0` across **all projects**. Set
   `WEBHOOK_SIGNING_ALLOW_PLAINTEXT=0` on every service and restart.
   Run `python manage.py check --deploy --fail-level WARNING`.
6. Send a synthetic event to the owned HMAC-verifying staging receiver. Confirm
   its signature, durable receipt, exactly one quota unit and final status.

Do not deploy an old plaintext-only binary after ciphertext writes. Migration
rollback refuses to remove the ciphertext column while encrypted rows exist.
Application rollback must retain a compatible reader and the keyring. A DB
snapshot predating cutover alone is not a safe rollback: account for new events
and deliveries since that snapshot.

## Rotation and missing-key recovery

Add a new key ID while retaining old IDs; change the active ID everywhere,
then run the explicit backfill to rewrap existing rows. Verify zero rows use
old IDs before removing any old key, including retained backups' key needs.
Retain recoverable historical key versions for the backup retention period.
This rotates wrapping keys, not receiver HMAC credentials. Receiver credential
rotation remains an explicit destination operation.

A missing/unreadable key pauses pending deliveries, clears their lease and
retries after 60 seconds without an HTTP attempt. The dashboard counts blocked
credentials. Restore the correct keyring, then confirm delivery resumes. Never
replace a missing key with random bytes under the same ID. Do not automatically
rotate receivers to hide an encryption failure.

## Recovery rehearsal

In an isolated PostgreSQL environment, create synthetic destinations, encrypt
and backfill, back up with `pg_dump --format=custom`, restore into a fresh DB,
and verify with the separately restored keyring that the exact original HMAC
key still signs a receiver-verifiable event. Repeat with a missing/wrong key:
reads/sending must fail closed; restoring the correct key must recover. Record
DB and key backup dates, restored counts, signature verification, elapsed
recovery time and any lost-event interval. Never use customer payloads in a
local rehearsal. A synthetic local rehearsal does not prove the production
backup schedule, storage durability or the business's RPO/RTO.
