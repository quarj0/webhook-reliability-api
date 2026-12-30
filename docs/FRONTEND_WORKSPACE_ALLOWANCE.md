# Workspace allowance frontend integration

Uses the merged #392 additive billing workspace_allowance and usage allowance fields. Prefer the single billing response. Only older responses missing the workspace_allowance property trigger a bounded legacy usage read. Malformed new data remains unavailable, not silently replaced with old data. The UI displays recorded UTC-month acceptance separately from unsettled reserved units and reconciled counts, never adds reservations to accepted totals or subtracts them from backend remaining balances. No new runtime controls or paid activation. Existing Team prepaid period, Flex credit and Paystack checkout behavior is preserved.

Required hosted acceptance: old/new backend, zero/nonzero allocations, reconciled archived usage, Team period boundaries, Flex purchases/refunds, invalid snapshot, owner/member scope, mobile and dark/light. Full CI and real paid-pilot verification are separate release requirements.
