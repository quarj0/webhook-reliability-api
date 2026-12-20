# Hosted image package and proposed same-server manifest

This package is **synthetic-only**. It must not be run with Braintree merchant
credentials, a real Hookstride database, an existing project/network/volume, an
HTTP receiver, or an edge route. The hosted script deliberately rejects
non-GitHub execution; never remove that guard. The separate
`host-only.compose.yml` is an operator-review input, not a deployment:
its render and image identity are checked in CI, but it is not started there
or approved for the current host by a green workflow. No host runner script
is included, and nothing should be started without separate operator approval.

## Archive verification and host gate

1. Verify the outer SHA-256 against trusted exact-run evidence; check all
   archive paths are expected, regular files before extracting privately. The
   outer archive contains only four Docker tar files, their JSON identity
   records, `source.tar`, provenance and the inner SHA256SUMS. Verify the inner
   checksums and inspect the exact source and workflow-run identity. Recompute
   each image JSON using `archive_identity.py`, checking tag, platform, archived
   index/manifest/config linkage and expected hosted identity.
2. Under the approved shared-daemon deployment lock, independently verify
   hostname, Docker/socket, daemon PID/start time, boot identity and namespace,
   then check project and image tags, networks, volumes, route and Docker pool
   inventory. Select a fresh, nonoverlapping RFC1918 /29 and verify enough
   capacity for four steady/app containers, one one-shot client and the Docker
   gateway. Never reuse the old demonstration subnet by assumption. The
   host-only manifest has a single internal bridge and never creates the
   baseline `delivery-egress` network. A digest may share existing image
   blobs; named package tags must be completely absent before load.
3. After separate approval, load the locally verified image archives, without
   a pull or build. For each package tag, independently compare the Docker
   platform, reported ID and available manifest descriptor with the
   tag-specific expected config/index/manifest chain. An unfamiliar ID is a
   refusal, not permission to add it to the receipt. Only preloaded unique
   tags verified against the archive may be passed to the manifest.
4. Stage a fresh private environment, two temporary distinct transport tokens,
   three **synthetic** SDK key files and socket directories with exact mapped
   nonroot ownership and restricted mode. Use only generated harmless
   fixture credentials/keys. Review every mount and role. The mount-only
   Compose render (from the verified source) must pass
   `validate_host_render.py` with the intended project, isolated /29 and four
   verified image tags. This only checks render shape, not live collision,
   daemon identity, file permissions or checkout integrity; those are
   separate checks. Validate the existing standalone capture profile
   separately, adding a fresh project name and expiry at most 15 minutes.
5. Orchestrate only scoped starts under an outer timeout and cleanup trap,
   with `--no-build --pull never`, exact image identity, and verified
   network/port/mount scope. Start the two fixture PostgreSQL containers;
   supply a disposable CA and hostname-valid TLS server cert to the Django
   DB and verify its negotiated verify-full connection. Run the fixture
   Go schema init then the packaged Django seed check, never against another
   database. Start only the API and networkless verifier, then the
   networkless capture profile. Prove actual SDK, relay, and capture Unix
   sockets and use the offline SDK generator with a networkless client;
   the capture HTTP test uses its local Unix socket exclusively. API and
   capture must not be attached to any pre-existing network or discoverable
   through any edge.
6. Require zero before, one receipt/event/workspace debit/outbox after, and
   zero attempts, plus timed capture exit/socket removal. There is no
   outbound delivery, deployed worker, provider callback or live capability
   result. Remove capture and both temporary fixture DBs/networks/volumes,
   remove only this archive's loaded named tags, delete the test paths and
   verify their absence. Leave all prior images/services/apps untouched.
   If preflight or any proof fails, stop; never resolve it by adding ports,
   disabling TLS, using a real receiver or weakening the isolation boundary.
