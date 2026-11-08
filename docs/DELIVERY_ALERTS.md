# Terminal delivery failure alerts

Tracking: #167. Default **OFF**, no event billing, owner-only management.

## User behavior

In a project, open **Failure alerts**. The owner can enable notification to
their **verified account email address**, pause it or request a test message.
Do not accept arbitrary recipient addresses; this avoids converting the
feature into an email relay. Existing project members do not inherit the
ability to opt in on behalf of a different user.

Only a **terminal failed** event (after non-retryable HTTP failure or exhausted
retry attempts) is eligible. Temporary 429/5xx/timeout retries do not send
messages. One event creates at most one outbox record; a manual replay is a
separate event and can lead to a separate alert if it eventually fails.

Each project reserves at most **five alert emails per UTC hour**; additional
events are stored as suppressed and remain visible as event failures in
Activity. Do not silently promise that every failure sends an email.
The dashboard displays a 24-hour suppressed count. Enabling alerts does not
send emails for historical failures; a reconciliation task considers only
events whose final failing attempt occurred after the opt-in change.

A pending or retrying notification is suppressed when the owner pauses alerts.
A message that a provider has already accepted cannot be recalled. Transfer
of account ownership invalidates the old recipient's eligibility. A test
message is capped to one request per project per hour.

## Security, reliability and privacy invariants

- Authenticated Control API owner role with verified MFA for privileged
  tokens; public Project API keys cannot change alert preferences.
- Only the account's active owner, to the original verified email address.
- No raw event payload, destination URL, signature, bearer token, response
  preview, provider signing secret or payment data in email or outbox.
- Outbox rows and per-hour reservation rows are database-backed. A duplicate
  Celery publication does not create another notification.
- Delivery attempts use a lease, run outside row-locked transactions, and
  retry after bounded delays; persistent failures become `exhausted`.
  Do not swallow email API failures as sent.
- Resend's request `Idempotency-Key` uses the stable outbox UUID for
  retries; check current provider semantics and accepted requests on staging.
  Idempotency is bounded by the provider's retention window.
- Failures are never retried as billing events. This feature does **not**
  increase webhook usage or change project quotas.
- No automatic outbound test email unless the owner explicitly requests it.
- Application logs include only the email exception class, not response
  content or credentials.
- No subprocess or external AI support action can change alert preferences
  without an authenticated owner action.

## Rollout gate

1. Apply the migration for `apps.alerts` on staging and run `makemigrations --check
   --dry-run`, Django tests and backend integration checks.
2. Confirm both Celery worker and Beat register `apps.alerts.tasks`.
3. Test signed-in owner and viewer, foreign project access, test-email 429,
   disable/re-enable behavior, terminal failure event, and real inbox receipt
   in a disposable staging workspace. Never use customer data.
4. Confirm Resend sender configured, verified recipient and provider API
   success, without logging the API key.
5. Check rate window, reconciliation, crashed send worker, repeated tasks and
   unsubscribe race handling.
6. Confirm UI mobile layout, no extra billable usage, and no billing
   side effects. Enable per project only when the owner chooses.

Do not claim alerts are live until staging and release checks pass.
