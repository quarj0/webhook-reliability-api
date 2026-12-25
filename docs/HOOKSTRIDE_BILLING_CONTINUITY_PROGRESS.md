# Billing continuity progress and review ledger

## 2026-12-16 — foundation / spending-cap increment

- PR #893 prior head: bdf60168ab940c10bebdf861c7d555e7151e5076. Push CI run 49800478151 passed (backend Test, lint and hosted-runner verification successful), backend dev API + Compose run 49800478480 passed; PR CodeQL run 49800555215 passed. No submitted review or inline thread returned. Do not treat this as approval. No manual review requested.
- Reconcile the billing workstream non-destructively with backend-dev 453120e009e26d8d72d5606d775d230c5bf8b1d1. Only the three original billing files and the isolated spending-cap module, its tests and this ledger are added; no runtime integration or pricing activation.
- Spending cap: exact cumulative candidate usage charge plus other commitments in the same cap, with no rounding before admission. Pure arithmetic only; caller must enforce consent, currency and tax, distinguish already-funded credits from metered usage, obtain authoritative ledger snapshot and atomically reserve under the existing account/grant authority. Not a payment or admission mechanism.
- Isolated local arithmetic fixture: 14 tests passed on Python 3.13; repository exact-head CI on Python 3.14.6 is required after synchronization. No full local checkout or PostgreSQL test.
- R2 PRs #871, #841 and #859 remain open on inspection. Reuse fleet grant/reconciliation and respect retirement boundaries. R3 plan remains separate. No runtime or schema edits in this increment.
- Next: check both push and pull_request workflows on the new exact head, review evidence and security blockers; retain the safe slice for review. Independently develop resource quote/constraint validation from current backend-dev without waiting on the review. Audit grant and metering lifecycle before runtime reservations; no new independent balance.

## 2026-12-24 — approved pricing direction, non-payable planning catalog v2

- Exact owner-approved starting prices and graduated schedules recorded in candidate code. Existing live billing, checkout, payment ledgers, plan grants and historical receipts unchanged. Candidate custom configuration costs require independently measured margins, capacity and actual settlement/tax/consent gates.
- Public/owner quote fixtures, rational rounding, exact marginal rate boundaries, configuration add-on limits, and prospective payload-credit boundaries are testable without provider actions. Upper quote limits mean commercial discussion, not allocated capacity. Preserve the existing payload maximum and historical unit policy.
- Keep this and all companion changes open and review-only. Do not merge or deploy until review is available and integration is explicitly authorized.

- Candidate `continuity-draft-3` allows selecting any whole day of Custom retention from 7 through 90 at the included price; 90 stays the default. Above 90 only the existing 30-day increments through 360 days are quoted. This does not change live terms or retention.

- Candidate `continuity-draft-5` preserves all prices, credit and capacity arithmetic from draft-3 and updates proposed packaging: mTLS Flex/Team/Custom; SAML SSO Team/Custom; MFA/Google sign-in all plans; white-label portal all paid plans; priority support Custom. Contractual SLA is planned internally, deliberately not included in the advertised catalog until production evidence supports an approved commitment. This is advisory packaging, not a live grant, payment authorization, or uptime guarantee.

- Candidate `continuity-draft-6` adds the approved proposed white-label packaging without changing prices: logo, brand name and accent on Flex/Team/Custom; one verified customer-owned portal subdomain included on Team/Custom; Flex optional recurring hostname-hosting add-on, price and payment terms unapproved. Free stays Hookstride-branded. No actual Cloudflare provisioning, payable add-on, public claim or SLA activation.

- Candidate `continuity-draft-7` records the proposed $5/year Flex custom-portal-hostname add-on for one customer-owned hostname. It is advisory and cannot be used for checkout, automatic charging or runtime provisioning.
