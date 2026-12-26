# Release 2: restricted history v2 draft

Review-only; not installed or invoked by the current production API. Exact main
25f6d0bb and staged backend-dev 4e50f571 remain independent. This draft's
versioned functions are deliberately not in bootstrap, schema initialization,
Go routing, production ACLs or readiness. New wrappers keep legacy functions
and their return types untouched. A future activation must deploy the additive
Go schema, exact reviewed scoped key publisher and new route/readiness inventory
together, with actual restricted-role proof. Do not add these functions to an
active grant or manually run this draft on a production database.

The wrappers derive tenant/project from one unique live 32-byte key digest,
authenticate the actual restricted runtime session (not SET ROLE), require a
fresh Production configuration and nonrevoked unexpired credential, and use
fully qualified SECURITY DEFINER read-only SQL with fixed pg_catalog path.
Explicit export requires an actual scoped project API credential; legacy NULL
keys and dashboard keys cannot become project-export grants. Dashboard-only
preview and private export retain the dedicated dashboard-key boundary.
Public issuance vocabulary is still 13; the staged export operation is tested
only with synthetic explicit scope as part of future commissioning.

The v2 detail/list/stats return the staged fields, including receiver/dispatch
and observed timing, held expiry, transport and scoped polling group/lease
acknowledgement. Expired/missing-deadline held payloads are never returned, and
preview is only dashboard-authorized, non-held, at most 4096 bytes. Response
body remains suppressed. Revalidate request header evidence against exact
server-generated metadata and credential presence redaction; response evidence
against recognized protocol metadata. Unknown historical failure text is not
returned (reports unknown), not mislabeled as a valid error. Last 100 attempts
are bounded. List limits are ordinary/project export 200, dashboard export 2000,
offset <=1,000,000, export offset zero; filter lengths match staged Go validator,
invalid UUID/time/status/filter and malformed inputs return no authorized row.
The future browser/Go adapter must honor those bounds and existing export byte
budget; no new UI or HTTP route is part of this draft.

Hosted fixture is the original production private topology/PG18.7 shared DB
rehearsal, concatenating a disposable schema emulation, the non-installed draft
and assertions in one rolled-back transaction. Temporarily add the exact
needed future column types, polling lease identity fields and test records;
temporarily grant only three wrappers to the actual fixture API session role.
It proves dormant no-access, role mismatch, uniqueness, lease expiry, revocation,
cross-project event/polling, export scope, preview, HTTP status/filter,
future held/polling counts, evidence redaction, malformed requests and no direct
table or internal-helper permission. Existing legacy readiness must be true
before the fixture grant, false during extra uncommissioned grants, then true
after revocation; all temporary SQL and fixture records roll back.
