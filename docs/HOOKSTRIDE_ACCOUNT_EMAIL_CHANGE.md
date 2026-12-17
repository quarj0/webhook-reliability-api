# Dashboard primary email change

The existing replacement dashboard has Send Verification, Verify & Switch and
Cancel actions, with a six-digit input. This backend contract does not change
that interface or enable any browser mock verification.

- GET /control/v2/security/email-change/: current session's pending challenge,
  or null. POST the new email to the same endpoint to start; DELETE cancels
  only the current session's challenge.
- POST /control/v2/security/email-change/verify/ with challenge UUID and code
  performs the identity change and returns the existing UserSerializer.
- Start and verify require a recent (20-minute) interactive dashboard session,
  including recent MFA when enrolled. All access requires HTTPS. The proof is
  separate from sign-in/registration codes, expires after ten minutes, is
  bound to the initiating authenticated user/session, previous email, new email
  and challenge identifier, and allows at most five guesses. Account/target/IP
  rates are separate from login-code budgets. No raw code is persisted.
- A different account or another session cannot inspect, verify or cancel
  the challenge. Only a new authorized request by the same account replaces it.
  Already occupied addresses get a decoy challenge without mail, and uniqueness
  is checked again at commit.
- The canonical username and primary email change together. Existing memberships,
  workspaces, projects, billing state and management credentials remain unchanged.
  Other dashboard sessions are revoked. Rotation of the unusable password marker
  invalidates legacy Django web sessions and pending MFA proofs (even after a
  change back to the old address). Existing cached MFA challenges dating before
  this rollout must restart. A best-effort notice is sent to the previous email;
  the initiating Control API session remains valid.
- Federated/legacy-password or staff identities are explicitly denied until a
  separately designed linked-account flow exists. Do not silently disconnect a
  Google identity or imply an email change succeeded for those accounts.
- Bounded periodic cleanup removes expired/unusable challenges. The new model
  inherits account/session ownership through foreign keys and API predicates;
  this is not a claim of database RLS.

Staging: use the existing configured Resend transport; test actual delivery,
freshness, expiry, replay, cross-session/tenant access and the new-email login.
No production promotion or frontend change is included in this patch.
