# Public CI and private operations

The staging and production summaries identify CI candidates only. They do
not trigger Coolify, grant approval or provide staging acceptance evidence.
Use the separately approved private deployment procedure. Recheck the
current branch SHA, CI, rehearsal lock, environment approvals and image
identity before staging. Verify both Django and Go revisions and record
staging acceptance. Hold production until release approval, backup,
migration and rollback checks are complete. If the private route is
unavailable, stop. Never reconnect persistent runners to public workflows.

The two Contabo scripts preserve legacy read-only diagnostics for authorized
operators on the target machine under the existing gha-hookstride account.
They are optional and do not require runner registration. Do not create an
account or enable a runner to run these checks.
