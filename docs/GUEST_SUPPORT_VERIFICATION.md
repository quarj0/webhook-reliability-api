# Guest support verification contract

This backend slice supports guests who explicitly opt into following a new
ticket without an account. Existing guest tickets, authenticated tickets and
project/workspace tickets are not backfilled or accessible via the guest API.

1. Anonymous POST `/control/v1/support/tickets/` with the usual issue details,
   email and `guest_portal: true` returns a public reference and
   `guest_ticket_id`. The confirmation email includes the same locator in
   `/support/ticket?guest_ticket={id}`, which requires verification. The ID
   is not an authentication credential.
2. POST `/control/v1/support/guest/{id}/start/` with the original email.
   Return the same 202 response for an unknown, throttled-per-ticket or
   mismatched ticket. Only a matched request queues an eight-digit code via
   the existing support outbox. The outbox stores a random nonce, not the code.
3. POST `/control/v1/support/guest/{id}/verify/` with the code. It lasts 15
   minutes, allows five attempts, and can be redeemed once. The successful
   response contains an opaque session and its expiration. The backend only
   stores its HMAC. Re-verification replaces the old session.
4. GET `/control/v1/support/guest/{id}/` with the dedicated
   `Authorization: SupportGuest …` header. A session lasts seven days and
   only grants access to this ticket's redacted customer-visible thread.
   No account access, project details, AI transcript or internal notes.

A same-origin frontend relay must keep the session in a Secure, HttpOnly,
SameSite cookie scoped to the guest portal and never expose it as browser
JavaScript data, in URLs or logs. Validate request origin on writes. Existing
support email replies are unchanged. The frontend relay is not implemented
here. Release the portal only after the API and support email worker run the
same revision; then verify browser restoration and staff messaging in dev.
Retain the schema on an app rollback: once guest replies exist, a schema
rollback would require addressing authorless messages without losing data.
