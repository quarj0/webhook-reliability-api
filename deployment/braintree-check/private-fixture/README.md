# Private synthetic rehearsal package

This runs two existing tests in one throwaway Linux amd64 container. The real
Unix socket test uses an in-memory accept fixture; the adjacent disposable
PostgreSQL test independently verifies durable acceptance, one quota debit,
retry deduplication and signed HTTPS delivery to localhost. The Python SDK
is offline and uses only synthetic credentials. This does not commission
a project, exercise a deployed relay, open HTTPS or validate a real callback.

The branch-only hosted workflow builds from the exact reviewed revision,
resolves the versioned PostgreSQL base to the immutable digest recorded in
the provenance, pins the Go/uv/Python inputs and uses the frozen official SDK
dependency group. It runs both tests in one capped, nonroot, network-none
container on GitHub's disposable runner and removes the container before
exporting the local image. No registry push.

## Authorized host rehearsal, only after hosted success

1. Download the artifact from the verified repository run for the reviewed
   commit. Confirm its SHA-256 and provenance on a trusted machine before
   transfer and again at the destination. Use approved private transfer.
2. On the authorized host in a private directory, confirm Linux amd64, free
   memory/storage and a fresh project-only tag/container name. Inspect the
   archive manifest before loading: one image, only the reviewed
   hookstride-braintree-private-fixture:<commit> tag. If that tag or name
   already exists, stop. Load only the tested artifact and verify its image
   ID against the recorded provenance.
3. Use only the hosted workflow's create arguments against that image ID
   and a fresh host-specific name: pull never, network none, read-only
   root, no restart, all capabilities dropped, no new privileges, 1 CPU,
   768 MiB, 96 PIDs, no Docker logging, and only a capped /tmp tmpfs. No
   directories, host volumes, ports, sockets or secrets are mounted.
   Inspect the exact created ID before starting with a 130-second timeout.
4. Confirm the single sanitized pass line. If it fails, leave HTTPS closed.
   Remove only the exact newly created container ID and freshly loaded
   fixture tag, verify both are gone, and delete the private temporary
   archive. Never use prune or touch pre-existing resources.

The OCI image is larger than the separate dry-run-only archive because it
contains PostgreSQL, pinned Python, the locked SDK and compiled tests.
Do not install these directly on the host or use an existing database.
