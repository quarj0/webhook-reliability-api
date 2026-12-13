# CI host resource coordination

The December 12 self-hosted capacity run at 520 offers/s accepted 3515/4160;
CPU PSI some avg10 reached 74.49%. The independent hosted fixture passed.
This is evidence of scheduling pressure, not proof of a single causal process.

The rootless CI wrapper now uses a lock in the verified CI user's runtime
directory. Open-loop and explicit load/diagnostic modes take an exclusive
lock. Other cooperating rootless builds and PostgreSQL fixtures take shared
locks. Lock acquisition expires after 240 seconds with a failing exit status;
no acceptance assertion or deployment requirement is weakened. The lock covers daemon setup, the test and cleanup. A Python supervisor owns
its descriptor, forwards SIGINT/SIGTERM once to the child process group,
and waits for the child to exit before releasing it. Children do not inherit
the descriptor. Forced SIGKILL of the supervisor or a host crash cannot
preserve this cooperative guarantee.

This is an incremental mitigation, not a resource reservation. Older branch
revisions, other runner users, native builds outside this wrapper, and Coolify
or live services do not participate. Do not change production cgroups or claim
capacity is isolated solely because these checks pass. Before repeating
capacity tests, synchronize relevant branches and verify runner topology,
host pressure and actual CPU/memory reservations. If pressure persists,
provision a dedicated capacity runner (separate host preferred) with fixed
resources and no application workloads. Never grant CI sudo or Docker socket
access or pause production services to obtain a passing benchmark.

The strict self-hosted capacity gate remains mandatory. Compare matching
revisions using the unchanged workloads and report misses, 429/503, errors,
durable receipts, and p99 along with CPU pressure.
