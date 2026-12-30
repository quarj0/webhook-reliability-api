# Main destination secret step-up review-only

The canonical dashboard v2 challenge, reveal and rotate operations from DEV
#1478 are adapted to the exact regular browser-auth and dormant migration
stack. This does not activate SAML, device sessions, Standard Webhooks signing,
polling or new provider authority. Only existing HTTP Hookstride HMAC
destinations are eligible. Old browser tokens without a recorded interactive
login method must sign in afresh. Existing named control tokens retain their
exact-project legacy operation, but browser tokens cannot use it as a step-up
bypass; the current main dashboard relay does not expose that old operation.

The list/create/patch/delete and existing delivery contract source remains
unchanged. No new network or Go authority. A source rotation is not reported
as a completed Go projection. Challenges bind actor/session/member/account/
project/destination/revision/operation and exact current MFA/identity; codes
single-use, bounded attempts/expiry, no secret/audit payload in logs. Both v1
legacy browser bypass and v1 alias of the new route are denied.

Protected deployment remains held on the exact source schema, role and reviewed
runtime prerequisites. Dedicated hosted PostgreSQL executes the native
challenge/rotation, committed late-role revocation, competing destination
lock and one-use concurrency cases along with the old destination API tests.
Only synthetic credentials and mocked verification mail are used.
