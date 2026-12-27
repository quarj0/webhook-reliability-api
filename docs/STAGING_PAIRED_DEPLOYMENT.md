# Staging paired deployment queue

Backend DEV checks may overlap across immutable revisions. The actual
Coolify deployment job retains its one-running `coolify-staging` group and
uses native `queue: max` so a late older candidate cannot replace a newer
waiting candidate (GitHub's documented maximum is 100 pending jobs). Stale
candidates are skipped before the first Django trigger. An already started
Django rollout must be confirmed at the exact reviewed commit. Every successful or uncertain pin requires exact saved SHA, app identity,
branch, Compose path and disabled auto-deploy readback after provider idle
checks, then a final candidate/pair proof before the trigger. Only that
same job's successful deployment receipt can begin matching Go; the Go
step reobserves the provider receipt and Django's current exact application
pin even if a newer commit arrived. A newer pair enters only after the
running pair leaves the singleton group. No runtime deployment is added
for tooling-only pushes; immutable image validation remains unchanged.

Before pinning or triggering either provider app the job verifies both
specific staging application deployment inventories through the documented
read-only per-app list API. Pages must be complete and stable with distinct
receipt IDs and known terminal status (finished, failed, cancelled-by-user,
skipped); active, unknown, partial or excessively large history fails closed.
The guarded maximum is 5,000 historical jobs per app, not an unbounded read.
Other app inventories are not read; raw response logs/configuration are not
printed or retained. The exact configured Coolify version and read token
must support this endpoint and documented shape before this path can run.
No fallback can assume an unknown previous provider trigger finished. A real
terminal failure never manufactures a matching Django success receipt; a
later exact reviewed pair may repair it after the provider is terminal.
Manual intervention, provider crash and native explicit cancellation still
cannot be made atomic across two external apps: the next pair must verify
actual provider terminal state rather than blindly trigger again.

References: [GitHub native concurrency queues](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency),
[Coolify per-app deployment list](https://coolify.io/docs/api/endpoints/deployments/list-deployments-by-app-uuid),
[Coolify terminal statuses](https://github.com/coollabsio/coolify/blob/main/app/Enums/ApplicationDeploymentStatus.php).
