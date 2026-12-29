# Dormant restricted Production workspace event-rate authority

Source comparison: backend-dev `8efc104d73a625d8ec00f4e3eb69ea1c6bcc0d5a`, PR #1498,
on the reviewed main restricted-read prerequisite `83e4f1ffc4b03cbf7888e827bbe2c7b649b2caa3`.
The main API and publisher are not DEV schema owners. Neither runtime may
select or update the private rate tables directly. A separate scoped
execute-only contract is necessary.

This draft establishes the source-side identity, workspace/allocation/target,
complete project-roster, grant/handoff, current generation and finite lease
checks for the new weighted traffic budget. The restricted API independently
reauthorizes the exact write digest and project after lock acquisition.
A weighted batch charges its number of normalized fan-out events, at most
the existing 25 destinations. The Free/Flex/Team rates are 10/50/100
events per second with a five-second burst, based on current legacy source
entitlement (not a caller-supplied plan); Custom remains deferred until its
separate approved commercial authority. Existing per-project request admission
and actual acceptance/quota/receipt checks remain independent. Rate retries
consume traffic capacity, never purchased credits, and this does not change
idempotency or delivery/replay/source semantics. Publisher renewal preserves
virtual debt; an old publisher advances configuration generation without
stamping, so stale or partial authority fails closed rather than retaining
a higher rate.

The candidate adds two new private tables (no existing table rewrite), two
ungranted security definer entrypoints and two private ungranted helpers.
No install, renderer, controller manifest, startup readiness, existing
runtime route, publisher call, role grant, new paid plan, traffic switch,
or production data change is authorized here. The only test grants and
password are in the dedicated disposable hosted PostgreSQL fixture.

Future integration must include the exact owner-reviewed forward SQL manifest,
complete immutable old/new API and publisher SQL inventory, mixed-version
proof (publisher stamp and configuration publication under the same verified
transaction, all active workspaces stamped before new API), actual Go
entrypoint fan-out tests, TLS-restricted roles, concurrency/lock and real
performance proof. Direct DEV schema-owner statements and DEV flag-based
startup are not a production compatibility path.
