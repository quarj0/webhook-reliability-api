# Ticket-only Hookstride Ops access

The Support Desk uses the existing dedicated Cloudflare Access assertion and
Django authentication database. Do not make support-only agents Django staff
or grant billing, campaign, audit, workspace, or infrastructure permissions.

To provision an agent, use an active non-staff Django user with a unique
matching email. Add the user to the **Hookstride Support Desk** Django group.
Grant `support.view_supportticket` for triage and add
`support.change_supportticket` for replying and working tickets. Permissions
are checked for the current request. Configure the same identity in the
existing operator Access policy and allowlist. No additional environment
switch or service is required. Offboarding must revoke existing operator
Access and remove their Django permission/group membership.

Ticket-only agents see unassigned tickets and their own cases. A write requires
a prior claim or an explicit claim in the same request. They may transfer a
ticket to an eligible operator; case writes and detailed reads continue to be
audited. The role does not grant access to projects, payment administration,
announcements, the global audit log, or the operational overview or backup
health endpoints. Existing staff operator behavior is unchanged.

A ticket need not have a project or workspace. Public replies and internal
notes remain distinct. Support actions use the existing audited ticket workflow
and are not grants to alter account security or customer infrastructure.
