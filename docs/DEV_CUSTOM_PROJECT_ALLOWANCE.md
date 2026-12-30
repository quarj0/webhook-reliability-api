# Custom project allowances on DEV

A dashboard estimate is a request for commercial review. It cannot change project
capacity, issue event units, or authorize a payment.

Apply billing migration 0012 before deploying code that reads contracts.
When recording an independently approved agreement with
`record_enterprise_contract`, include `--project-limit N` only if the signed
terms specify a Production project allowance from 10 through 50. Omission
preserves the underlying plan limit. A replacement agreement must restate
the negotiated count. The command records the count in the workspace audit log.

The active allowance is the larger of the approved count and any existing
plan allowance. An unlimited plan stays unlimited. Counts never stack.
Check Projects and Billing → Configure Custom against the same workspace.
Testing is separate. Existing projects survive expiration or revocation.
New creation resumes when the active count falls below the effective limit.

For rollback, revert application readers and writers first and retain the
nullable column. Reversing migration 0012 discards negotiated counts. Export
and reconcile approved terms before removing that column.
