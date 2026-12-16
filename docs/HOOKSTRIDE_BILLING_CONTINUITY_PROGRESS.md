# Billing continuity progress and review ledger

## 2026-12-16 — foundation / spending-cap increment

- PR #893 prior head: bdf60168ab940c10bebdf861c7d555e7151e5076. Push CI run 49800478151 passed (backend Test, lint and hosted-runner verification successful), backend dev API + Compose run 49800478480 passed; PR CodeQL run 49800555215 passed. No submitted review or inline thread returned. Do not treat this as approval. No manual review requested.
- Reconcile the billing workstream non-destructively with backend-dev 453120e009e26d8d72d5606d775d230c5bf8b1d1. Only the three original billing files and the isolated spending-cap module, its tests and this ledger are added; no runtime integration or pricing activation.
- Spending cap: exact cumulative candidate usage charge plus other commitments in the same cap, with no rounding before admission. Pure arithmetic only; caller must enforce consent, currency and tax, distinguish already-funded credits from metered usage, obtain authoritative ledger snapshot and atomically reserve under the existing account/grant authority. Not a payment or admission mechanism.
- Isolated local arithmetic fixture: 14 tests passed on Python 3.13; repository exact-head CI on Python 3.14.6 is required after synchronization. No full local checkout or PostgreSQL test.
- R2 PRs #871, #841 and #859 remain open on inspection. Reuse fleet grant/reconciliation and respect retirement boundaries. R3 plan remains separate. No runtime or schema edits in this increment.
- Next: check both push and pull_request workflows on the new exact head, review evidence and security blockers; merge safe slice into backend-dev when verified. Independently develop resource quote/constraint validation from current backend-dev without waiting on the review. Audit grant and metering lifecycle before runtime reservations; no new independent balance.
