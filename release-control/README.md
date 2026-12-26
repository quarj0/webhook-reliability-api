# Private bridge while source is temporarily public

**Review only.** Public CI remains unchanged. Do not grant any public
repository Actions access to a private package: GitHub documents that
forks of a public repository granted private package access may also have
access. Separate package visibility, repository linkage, access inheritance,
and Actions access are different controls. An anonymous denial alone is
not evidence that forks or authenticated accounts have no access.

Sources: [GitHub package permissions](https://docs.github.com/en/packages/learn-github-packages/about-permissions-for-github-packages);
[package access and visibility](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility);
[Actions package access and fork warning](https://docs.github.com/en/packages/managing-github-packages-using-github-actions-workflows/publishing-and-installing-a-package-with-github-actions).

## Zero private Actions minutes

The proposed private controller name is quarj0/hookstride-private-release-control.
Creating it, installing the reviewed template, selecting the exact control
commit, and changing package access are separately approved owner operations.
Do not change the existing package privacy or grant its credentials to the
public repo. Inspect the owner-visible ACL: disable public-source inheritance;
remove public repositories from bridge Manage Actions access; grant only the
specific private repo when a private runner is actually needed. Also review
existing production package permissions separately (do not automatically
remove access used by live deployments). The package API does not establish
the complete inherited/member/Actions ACL; record owner-verified settings
and independent source review before any app-image publication.

The inert template in templates/ is not a GitHub workflow here. It is a
manual-only scratch marker initializer/inspector for the private controller
once private minutes return. Configure actual private environment protection;
the name by itself does not prove approval protection. It uses the private
workflow's short-lived token, never public CI or PAT secrets. It verifies
metadata/private linkage and anonymous denial of an authenticated-existing
scratch tag. It writes no runtime image.

Alternatively use the owner-local generator in an isolated workstation
with already-authorized owner GH/container access, never a production
machine. Generate a script and inspect it before running. Example:

    python3 release-control/prepare_owner_marker.py release-control/templates/private-bridge-bootstrap.yml --source <reviewed-current-public-main-SHA> --control <reviewed-private-main-SHA> --action initialize-release2-legacy-bridge-package-only > marker.sh
    bash -n marker.sh

Execute only after owner ACL review and explicit scratch approval, with
arguments initialize-release2-legacy-bridge-package-only and
owner-reviewed-private-granular-access. For inspection choose the separate
inspect-bridge-package-only action and supply the actual initialization tag.
No runtime tag accepted; no package visibility/permission change attempted.
Use existing owner authorization in the terminal, never paste tokens in chat.

## Exact bridge build, not publication or admission

The owner-local build generator derives only the two reviewed #1195
base/overlay verification steps, checks the pinned workflow byte digest,
preserves the original image/config/layer/postimage checks and never pushes.
Generate from the reviewed original workflow:

    python3 release-control/prepare_owner_local_build.py .github/workflows/release2-legacy-bridge-publication.yml --reviewed-source-revision <exact-reviewed-public-main-SHA> > owner-build.sh
    bash -n owner-build.sh

Use the exact original recipe checkout 7664b0fde995856835c5ee3c2163a901cccc5b3d
with the reviewed main object available, a disposable isolated local classic
Docker image store and separately authorized read-only GitHub/R2 historical
audit credentials. The script requires explicit local-build and historical
read-audit approval, runs the original pinned historical audit (including
freshness, exact run/attempt/log checksum and R2 receipt), pins current
source main before and after, clears credential environment for Docker, and
labels its result owner-local. It does not fabricate hosted run IDs, issue an
admission receipt or authorize registry publication. No credentials printed.

The historical receipt must still pass the original 14-day validator
(known near Dec 28). If expired, stop. Obtain separately reviewed fresh
immutable historical provenance from the original authenticated archive/log
and independently pin the actual serving image; design and review the
renewal proof explicitly. Do not edit expiry, timestamps or use a rebuild
substitute. No R2 write or receipt renewal authority was granted here.

Runtime publication needs separate owner approval after private ACL evidence,
review of the actual built image and historical evidence, and a reviewed
local-publication or private-workflow receipt verifier which authenticates
the distinct controller/owner provenance. Existing #1195 verification
requires real GitHub run IDs in the original source repository; a local build
or private controller run must not be passed off as that run. This draft
intentionally does not implement an accepting replacement or runtime push.
When the original repo returns private, use the normal reviewed private
workflow only after package linkage/explicit Actions access is reconciled
under a separate review; keep all host, actual restore and dual-route gates.

## Receipt trust extension (offline prototype)

owner_attestation.py defines a domain-separated, canonical Ed25519 owner
signature over a versioned local publication, exact reviewed source/control
versions, independently pinned tool hash, immutable historical checksum,
recipe and registry manifest/config plus hash of verified round-trip
evidence. The key fingerprint must be separately enrolled by the owner in
a trusted private verifier, never accepted from the receipt itself. An
independent verifier must actually run the original fresh historical audit,
retrieve the private manifest/config and validate round-trip/layer/postimage
evidence, confirm private repository/linkage/granular ACL and anonymous
denial, and produce the exact expected document from those verified values.
Passing submitted JSON back as the expected document is prohibited. There
is no consumer or operator configuration enrolled by this draft.

The attestation prototype admits only review evidence, never deployment.
It does not replace the 14-day historical freshness or exact source checks.
Actual signing key enrollment, verifier installation, owner-local runtime
publication and any R2 receipt write remain distinct owner-approved gates.

The 24-hour freshness check is not a one-time-use or replay ledger.
Repeated identical verification returns review evidence only. A future
admission verifier must install an independently enrolled owner key and
trusted observer, bound all raw inputs, and durably consume explicit,
one-time operator authorization under its existing reviewed host writer
lock. Read-only repetition never grants admission or permits a replayed
publication, receipt write, or routing action.

## Isolated classic-store, nonpublishing rehearsal

The owner's ordinary Docker 29.10.2 daemon uses containerd's snapshotter.
Do not change or restart it, modify its global configuration, or hide its
existing containers. Docker's [image store guide](https://docs.docker.com/engine/storage/containerd/)
explains the different storage identities. The bridge proof requires the
original reviewed Docker v2 manifest, exact saved config ID, seven inherited
layer descriptors/diff IDs and two verified immutable overlay layers. Never
assert that a containerd manifest ID is the Docker classic config ID.

Use an independently reviewed disposable classic-store VM, or a separate
rootless daemon on the owner's workstation only if prerequisite tooling is
already available. See Docker's [rootless daemon guidance](https://docs.docker.com/engine/security/rootless/tips/).
Do not install or modify workstation services, create a default context or
touch the production host from this procedure. The isolated-build generator
requires a canonical directory under /run/user/<uid>/hookstride-bridge-<random>,
owned by the non-root owner with mode 0700; the daemon must use its own
docker.sock and separate owner-private local disk data directory, rootless security mode, and classic
overlay2/fuse-overlayfs/vfs driver (no containerd snapshotter). Same explicit
socket is propagated to the scrubbed build, never the ordinary default daemon.

Owner only, after tool and exclusive isolated-daemon review: arrange a
temporary directory with mktemp under the existing XDG_RUNTIME_DIR, private
rootless state dir, separate private HOME/.cache disk data directory (local
filesystem allowlist and at least 8 GiB free), dedicated exec/pid paths, daemon config
features.containerd-snapshotter=false and explicit local Unix socket.
Use dockerd-rootless.sh directly, with separate XDG_RUNTIME_DIR and private
rootlesskit state, never setup/install the service or change default Docker.
A disposable VM is the alternative if rootless prerequisites are unavailable.
This is a reviewed proposal; actual daemon startup compatibility has not
been rehearsed here, and must be verified before authenticating/pulling.

Generate with prepare_isolated_build.py, the immutable original workflow,
current reviewed source main SHA (25f6d0bb22737de1e80a4734d886847d7d3a0076 at
the time of review), and --isolated-root exact dedicated runtime directory plus
--isolated-data-root exact private local disk directory. Run only
with verify-isolated-build-only and historical-audit-remains-separate.
Historical R2 reader credentials must not be copied to the workstation.
The generator retains the original exact immutable base/config/layer and
local postimage verification, but intentionally does not claim a historical
audit or run it on the workstation. This is not a registry write, signed
publication, or host admission. A trusted separate authorized read-only
observer must run the original fresh historical receipt audit and restore
proof before any actual bridge publication/admission. No production
credential or provider access from this review.

## One-use owner-local rehearsal bookkeeping (offline prototype)

owner_rehearsal_gate.py extends the original attestation proof with a separate
owner-signed 15-minute one-time nonce authorization and a distinct independently
enrolled observer Ed25519 key. The signed observer binds independently obtained
publication observation, exact current public source/private controller pins,
desired runtime receipt, exact currently serving historical revision/manifest/
ordered diff IDs, trusted host fingerprint, historical and ACL observations,
and anonymous denial. Both independently configured key fingerprints must
differ. Caller must obtain evidence on trusted isolated read-only context;
never construct expected values by echoing supplied JSON.

The public gate consumes only bounded canonical raw JSON bytes (64 KiB
per document), rejecting duplicate keys, excessive nesting, numeric values
including nonfinite extensions, and noncanonical encodings before any
signature verification. A SQLite transaction with unique nonce and manifest
constraints prevents repeated consumption (including concurrent attempts
and a fresh challenge for the same manifest). It refuses memory DBs, attached
databases, noncanonical/non-owner-private files, unsafe journaling and
synchronous below FULL. Caller must use durable verifier-owned local storage
(the code cannot prove filesystem durability), trusted externally enrolled challenge/key/host
pins, authenticated independent registry/host/history observation and existing
reviewed host writer lock. This is a review-only protocol, not installed in
the deployment controller; no signer, credentials, trusted observation
collector or production ledger is enrolled here. The result expressly
states deployment_authorized=false. No R2 receipt write or routing action.


The owner-only archived start_isolated_rehearsal.sh wrapper creates unique
private runtime and local disk directories, starts a foreground child
rootless daemon via its explicit socket/config (not systemd), verifies
actual Docker info rootless/classic/data directory before any authentication,
and supports verify-rootless-preflight-only (no private pull) or
verify-isolated-nonpublishing-build (exact local build checks). Its EXIT
trap stops only the child it started and deliberately retains both
directories; owner may inspect evidence and separately decide cleanup.
The ordinary Docker service, context, and production host are untouched.
There is no claim that actual rootless startup works before the owner's
read-only preflight; if unsupported, stop rather than changing host
security or storage configuration.


Docker classic may change its managed data root to mode 0710 during startup
(as observed in the owner's first successful isolated daemon). Do not weaken
the private outer disk directory. The launcher now creates a nested store
beneath the canonical owner-owned 0700 directory. Only that nested Docker
store may be 0700 or 0710; both must be canonical same-device directories
without access/default POSIX ACLs. The daemon's exact DockerRootDir must
match the nested store. The build rechecks these guards before credentials
and again inside the scrubbed environment. If any guard fails, only a line
number is emitted (no shell tracing or secret values); do not rerun blindly.

The first isolated local build verified the exact base and recipe and built
a bridge config, but rootless runc could not start its non-root Python
postimage check because applying the systemd scope was denied. This is not
a completed build verification. Rootless cgroup v2 relies on the owner's
user-systemd D-Bus session (see Docker's
[troubleshooting guide](https://docs.docker.com/engine/security/rootless/troubleshoot/)
and [runc cgroup v2 guide](https://github.com/opencontainers/runc/blob/main/docs/cgroup-v2.md)).
The wrapper now requires a same-owner canonical /run/user/<uid>/bus socket
and a read-only successful systemctl --user is-active check; it passes only
that explicit user-bus address into the scrubbed rootless daemon environment.
No ambient bus/proxy/credential env, service enabling, system daemon changes,
sudo, cgroup driver changes or security-control relaxation. If the bus isn't
available, stop; do not silently fall back. Once the immutable base manifest
and layer/config proof passes, an additional no-network, read-only,
no-new-privileges, cap-dropped execution probe as UID 10001 checks the
isolated runtime before rebuilding the overlay. The original full pre/postimage
verification remains unchanged. No runtime test actual execution is claimed
by the offline CI; the owner must separately verify this on the isolated
daemon. No image publication or deployment authority.

## Trusted host historical and current-serving observation

The owner independently completed the full isolated nonpublishing classic
build, including base 7-layer and 2-overlay checks and non-root runtime
postimages. The verified bridge config at this observation was
sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c.
Retain that isolated private store; do not publish a different rebuild
without exact local verification again.

The trusted_host_observation.py helper is a distinct read-only operation
for the actual Hookstride production VPS, not the workstation. Before
running the helper on the host, independently verify the exact reviewed
Git commit and extract only release-control/trusted_host_observation.py
and scripts/ops from the immutable reviewed tree into a new root-private
0700 temporary directory. Use a credential-scrubbed fresh public Git
checkout (no hooks or local mutable source); never install it in the
existing rollout directory or run a controller --apply. Execute the
archived helper as root with an isolated Python interpreter (-I -B), PATH
including /usr/local/bin for AWS CLI, and only exact reviewed current
source revision plus --confirm historical-serving-read-only. No shell
source of existing credentials; the helper reads only the five exact
allowlisted per-host READ config values from the protected root-owned
0600 /root/.config/hookstride/api-rollout.env file, refuses ambiguous
assignments and never prints any value. It reuses the existing historical
audit and read-only R2 role, exact 14-day freshness/log/receipt validation;
no writer credentials, R2 write, registry pull, production exec or route
change.

The helper additionally uses the existing read-only route identification,
private active-container profile, and origin/public health checks to pin
the old serving revision, exact container and image manifest, driver and
ordered seven diff IDs. It refuses pending rollover transitions or any
unexpected current image/route/health. Current source main and serving
observation are checked before and after the audit; this is not a route
writer lock or permission for any change. Output is only nonsecret
immutable identities, health, hashed local host identifier (never raw
machine-id), timestamp, audit proof and evidence SHA256, explicitly
deployment_authorized=false. Actual host trust and key attestation remain
separate: root operator must independently enroll owner and observer key
fingerprints and independently verify the exact desired runtime receipt,
private registry roundtrip/ACL, actual restored DB rehearsal, one-use
authorization and reviewed controller gate. This helper does not enroll
a key, issue an admission receipt, touch registry or DB state, or publish
the bridge. If historical evidence expires or actual serving identity
differs, stop; no timestamp manipulation or unsafe fallback.

## Retained-image publication plan (no writer installed)

The owner completed the full local classic-store bridge verification,
including protected base/postimage runtime checks, and retained its
exclusive isolated disk data directory
/home/quarjo/.cache/hookstride-bridge-data-cDYhbg4O. The exact verified
config is sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c.
Never substitute a rebuild or a tag. The separately reviewed
prepare_retained_bridge_check.py derives only the pinned isolated
launcher and exact original postimage verification. It refuses the
previous runtime socket or an active old PID, exclusively locks the
retained owner-private directory, requires explicit owner confirmation
that no other daemon or process is using the store, starts only a new
private daemon/runtime, and verifies the exact existing image ID. It
renders the reviewed recipe and repeats exact base/config/layer and
protected pre/postimage checks without rebuilding the image or pushing.
No default context or service change. Do not use a stale or altered
retained store; dedicated advisory lock is not a universal Docker lock,
so exclusivity is an owner prerequisite. Stop on any ambiguity, preserve
the local evidence.

The publication-plan verifier is pure review-only. It binds:
- independently enrolled distinct owner and observer Ed25519 public key
  fingerprints and a trusted private verifier-owned random challenge;
- fresh verified trusted-host historical/serving observation, current
  reviewed source main, private release-control repo SHA and exact
  historical base/receipt checksum/driver/route identity;
- exact retained bridge config and externally authenticated private
  package version inventory: original untagged partial version and
  successful scratch marker unchanged, no other versions/tags, no
  public Actions access, separately verified ACL and anonymous denial;
- unique owner-bridge-tag and owner-signed explicit review intent over
  the signed independent observer observation. The resulting review plan
  explicitly says publication_authorized=false and deployment_authorized=false.

Minimum safe actual sequence, each separately approved:
1. Verify fresh trusted-host historical/current serving evidence and
   independently enroll public key fingerprints (private owner signing key
   remains on workstation, operator-observer key remains on independently
   controlled trusted verifier). Never copy or print private keys or R2
   credentials. Store current desired-runtime receipt pin separately.
2. Independently authenticate current private package metadata/ACL and
   confirm exclusive mutation. Reopen the exact retained isolated store and
   verify the immutable config/recipe/7+2 layers and protected runtime
   checks again. Generate a fresh unique owner-bridge tag and signed
   review plan. No automatic repository workflow or public Actions grant.
3. Actual writer is not implemented or activated by this draft; only
   after separate explicit approval and exact fresh review, a narrowly
   scoped writer must recheck both prior versions and exact refs/config
   immediately before tagging/pushing only that retained config to the
   single new private tag; no deletion/overwrite, never use mutable
   latest tags. On uncertain completion, stop and independently inspect;
   never blindly retry. This uses the existing reviewed roundtrip recipe,
   not fabricated GitHub run evidence.
4. A different trusted isolated classic observer, with approved READ
   registry access (not the production daemon), must pull immutable
   manifest/config/layers by exact digest, compare the previously verified
   retained config, exact inherited 7+2 ordered layer descriptors and diff
   IDs, exact runtime configuration and protected pre/postimages, confirm
   prior versions remain unchanged plus exactly one new tag, and prove
   anonymous pull denied. It must independently re-audit the fresh
   historical receipt/serving pin and current exact desired runtime
   receipt; sign only that observed evidence. Do not echo publisher claims.
5. One-time ledger requires private canonical owner-only parent directory
   and database file without ACLs, safe durable SQLite mode and exact
   dedicated schema (nonce NOT NULL primary key, manifest UNIQUE, no
   trigger or extra schema objects). Under reviewed host writer lock,
   consume exact signed challenge once only after independently observed
   proof. This remains rehearsal bookkeeping, not installed in the
   controller. Actual immutable-image restore rehearsal, migration,
   bridge route and later authority transfer require their own approvals.

## Executable operator publication workflow (review only, not CI/deployment)

The owner completed fresh trusted-host read-only historical/serving audit at
2026-12-26T12:30:51.113970Z, evidence hash
40fb302d4c92b89c6e46fd92e30df16ec86aca013f297de44b6c1a6eb8fe9524 and
host fingerprint ba3fc3bf10c747319f42d035c6c1e73a6ffa1021713345354cdb2e6833e8c8ce.
This proves the reviewed legacy serving state at that instant only. Before
publication a new actual trusted historical/serving audit must pass and
be signed within the fifteen-minute acceptance window. Never reuse an
expired report or move the production host reader credentials elsewhere.

These inert, separately reviewed operator tools require actual operator
selection of trust contexts and approval before any invocation creating
keys or writing the registry. No executable step runs automatically in CI.
The workflow test exercises local synthetic keys and mocked registry
operations only.

1. Owner chooses an independent trusted package observer that already has
   approved read access to the two exact private images; no public Actions
   grant or transfer of production/owner registry credentials to another
   computer. If that trust context is not available, stop and resolve
   it first. The existing production receipt GitHub token is not assumed
   to have package read access. Never pull an image into the existing
   production Docker daemon to perform observation.
2. In separately approved owner-private 0700 directories, use archived
   operator_signing.py with --action enroll-local-key, --role owner
   (workstation), --role host (trusted receipt host) and --role observer
   (independent isolated package verifier), --directory exact directory
   and --confirm owner-reviewed-local-signing-only. The standard-library
   system-Python helper uses OpenSSL Ed25519, writes only a new 0600
   key without overwriting, and returns public key hex and SHA256
   fingerprint only. Verify/exchange public keys and fingerprints via a
   trusted operator channel, independently pin host and observer keys;
   do not send PEM private keys, R2 credentials or package tokens.
3. Immediately before publication, re-run the trusted host audit,
   canonicalize its exact evidence object (sorted keys, ASCII escaped,
   separators comma/colon, no trailing newline), sign role host on its
   existing trusted host with operator_signing.py --action
   sign-reviewed-document --document path and --signature
   path/host-<sha256 of canonical bytes>.signature. Only the nonsecret
   evidence bundle, detached signature and pinned public identity travel
   to the independent observer. Its own read-only authenticated
   observe_private_registry.py --expected-actor actual frozen reader
   account --expected-count 2 --known-ref exact scratch tag independently
   captures metadata and proves anonymous denial. It does not claim ACL
   verification: operator must independently inspect package settings and
   explicitly confirm no public repository grants or unwanted inheritance.
4. Observer uses compose_publication_documents.py observer with the actual
   host evidence bundle/signature, independently pinned host public key
   and fingerprint, trusted host fingerprint, current reviewed source
   revision, independently enrolled observer actor, fresh global
   challenge and enrollment SHA256, and its actual authenticated package observation. The
   explicit confirmation is independently-reviewed-private-acl-and-host-proof.
   It checks host signature and exact fresh proof before producing
   canonical observer.json. Sign it locally as observer. Owner uses
   compose_publication_documents.py owner to verify the independently
   pinned observer public key/signature, reviewed source and challenge
   originated by the trusted verifier (256-bit random, one use), then
   produces canonical owner.json with a unique owner-bridge tag. Sign
   locally as owner. These are review intents, not commands or admission.
5. Before any plan, the owner separately enrolls the one global authority
   in an already owner-private canonical 0700 directory
   /home/quarjo/.config/hookstride-release/authority. The explicit
   global_publication_journal.py --action enroll with
   --confirm owner-reviewed-one-time-global-publication-enrollment
   accepts a private canonical pins file containing separately verified
   owner_key_hex/owner_pin, observer_key_hex/observer_pin,
   host_key_hex/host_key_pin (all distinct), trusted_source,
   trusted_host_pin, observer_actor (distinct actual reader account),
   control_revision and config. It creates only NEW fixed anchor/journal
   files, binds their inode/device and exact non-overwriting schema;
   existing, missing or partial state must never be silently re-enrolled.
   The anchor's public SHA256 is independently pinned by observer and
   owner. A fresh verifier-approved issue-challenge operation records a
   nonce in this same authority journal; both signed documents bind
   this nonce and enrollment hash. Observer includes the actual host
   signature hex, independently enrolled host key pin and actual
   distinct reader actor; writer verifies all three signatures/pins
   directly. A per-plan trust.json is expressly rejected, not trusted.
   Plan directories contain only the canonical owner.json,
   owner.signature, observer.json and observer.signature, each 0600
   regular file. The writer holds one exclusive global authority lock,
   uses SQLite mode=rw only and rechecks inode/device, schema and static
   enrolled pins. Actual FD9 must identify and exclusively lock the
   canonical retained private image store. The writer re-executes the
   complete immutable base/config/layer/protected pre/postimage proof
   itself under that lock before its separate interactive typed approval.
   It atomically consumes the global verifier-issued challenge and
   reserves unique nonce/config/tag before any registry mutation.
   Copying plan directories, changing a challenge/tag, changing pins,
   recreating a journal or bypassing launcher proof cannot silently
   authorize a replay. If an error occurs after reservation, STOP;
   independently inspect, no retry/overwrite/reset/deletion.
6. The reviewer generates the actual launcher using
   prepare_retained_publication_launcher.py --launcher and exact pinned
   source archive (all release-control plus scripts/ops and immutable
   original workflow). Only after separate runtime-image registry-write
   approval may the owner invoke the generated launcher with
   publish-exclusive-retained-bridge-only, exact reviewed source,
   owner-confirmed-isolated-store-exclusive, exact plan directory,
   owner-reviewed-exclusive-registry-publication-only. It rechecks
   retained store and exact config, prompts via /dev/tty after full
   local proof, then tags/pushes only that image, verifies original Docker
   v2 single-platform registry roundtrip and exact post inventory plus
   anonymous denial. It does not use BuildKit re-publication or disable
   actual runtime provenance to accommodate the scratch marker issue.
   No fabricated hosted run ID. Result owner-local, no deployment authority.
7. Independent trusted observer uses archived
   prepare_independent_registry_observer.py --launcher on a separate
   isolated classic rootless daemon/context with existing approved
   package READ credentials. Its mode verify-independent-registry-only
   takes reviewed source, actual authenticated reader account, exact
   published manifest digest and unique owner tag, plus explicit
   independent-read-only-registry-context-owner-approved and
   existing-old-base-read-authority-separately-verified (only if such
   separate read authority genuinely already exists). It pulls exact
   immutable base and bridge, no rebuild/tag/push, repeats config/order,
   exact overlay payload and protected UID runtime checks, independently
   verifies registry roundtrip and exact prior/current version metadata,
   and proves anonymous denial. It is separate from the publisher and
   never runs against production Docker. Preserve the independent evidence
   and use the observer signing/key pins and one-use admission review
   ledger under their separately reviewed host authorization path. This
   draft does not install an admitting verifier, write R2 evidence, migrate
   DBs, switch traffic or grant access.


Independent read-only observer must use an actually distinct authenticated
reader actor (not quarj0 writer) and a different isolated data store; writer
store and writer account are rejected. Existing independent full original
roundtrip requires the exact historical base bytes as well as bridge.
Do not broaden a bridge-only reader's registry access to the old production
package. A reader with only the new bridge grant cannot yet execute the
original full preimage path: hold the observer until separately approved
existing old-base READ authority is established, or a reviewed equivalent
verification reconstructs the exact base locally from cryptographically
verified inherited bridge layer bytes and the pinned historical manifest/
config without accessing the old private package. No live mutation or
new old-package grant is authorized by this draft. The existing
prepublication metadata/anonymous-denial observation needs only the
dedicated bridge package reader.

## Bridge-only private control observer alternative

The owner chose the existing private release-control repository as trusted
observer if possible (its bridge package Actions grant is Read only).
Do not add public source Actions access, grant the old production package
to that repository, use a self-hosted runner or transfer owner credentials.
One-minute private budget probe failed before runner allocation (run
51949985196; no steps). No retry, spending change or private main workflow
installation without separate user approval and actual quota availability.

The bridge-only reconstruction helper needs only the immutable published
bridge image, and the exact original base raw manifest and config bytes
(hash-pinned via the historical receipt and original verifier). The old
metadata must be supplied by the owner via approved private channel,
never pasted in chat/logs or committed to public/private Git history:
the config can contain runtime env labels/defaults. No old layer bytes
or package access are transferred. The bridge's inherited seven compressed
layer descriptors and exact base config are independently authenticated
by the unchanged original registry roundtrip verifier. Docker-save outer
archive members are bounded, canonical relative regular files/directories
only (no traversal, duplicate, symlink/hardlink/special member), one image,
nine distinct layer locations. Stream all nine layers with bounded gzip
validation, verify exact uncompressed ordered diff IDs, preserve only the
first seven verified raw archive bytes. No filesystem extraction or
modification of nested layer paths. The original two overlay tars are
independently checked for exact expected regular file/UID/GID/0444/hash.

Create a new non-overwriting private Docker-load archive with the original
pinned base config bytes and first seven verified raw tar streams under
a unique local-only tag. On a separate disposable GitHub-hosted classic
daemon, load the archive (never old package pull); verify exact old config
ID and ordered rootfs, then protected UID10001 no-network/read-only
cap-dropped no-new-privileges Python preimage execution from reconstructed
base and postimage from actual immutable pulled bridge. The local synthetic
fixtures and hosted classic-load actual protected runtime proof are not
real private registry evidence. If classic store or metadata/byte proof
fails, stop and hold independent observer gate.

The native private-controller adapter checks exact private repo/main,
reviewed control SHA/workflow ref+SHA, actual hosted workflow_dispatch
owner actor/triggering actor, current public source ref without token
and exact pinned public tools revision, uses only private repo native
GITHUB_TOKEN contents:read/packages:read. Metadata-only mode verifies
exact two prior private package versions and anonymous denial; no private
pull. Bridge-proof mode requires actual unique tag/digest and exact prior
versions unchanged, privately supplied hash-pinned base metadata, pulls
only bridge and performs the reconstruction/runtime proof. Both modes
recheck private metadata/source/control after, produce canonical bounded
nonsecret evidence with native run/attempt identities and a SHA256 log
marker (artifact filename evidence.json). ACL review remains explicit.
No tokens or raw metadata in artifact/logs, no publication or deployment
permission. Actual independent reviewer must authenticate exact private
run/job/log/artifact and sign verified evidence in locally enrolled trusted
context, not trust publisher claims or pretend it was a source-repo run.
GitHub private artifact attestations may require Enterprise Cloud; no
assumption that this optional feature is available.


The inert private workflow installation template is
release-control/templates/private-bridge-observer.yml. It pins exact public
tools revision cc05c7ad13460f947ef8c2f36cb8de9e20862634, uses only
contents:read/packages:read native token and GitHub-hosted ubuntu-24.04,
manual owner-only exact reviewed private main/control/source refs, bounded
10-minute timeout. Installing it changes private-control main SHA; review
and pin the new actual commit/workflow ID/file SHA before any owner trust
enrollment. No install or dispatch yet. The owner must first confirm actual
private Actions allowance or explicitly approve bounded cost; failed
preallocation budget probe is not permission to retry/spend. Metadata-only
requires no old metadata, no pull and only known scratch/prior versions.
After actual separate publication, bridge-proof may receive exact original
base manifest/config bytes via separately authorized private repository
secret storage (base64, GitHub secret size limit applies; otherwise hold
and choose another approved private mechanism). These are sensitive private
metadata, not owner tokens/private keys; decode to private runner temp,
check raw known hashes, never print or artifact the bytes. No old package
read needed. Private run writes only nonsecret evidence artifact and
authenticated log checksum, native GitHub read-only evidence verifier
reacquires exact private workflow/run/attempt/job/log/artifact metadata
and canonical bytes, no extraction or owner key transfer. Native observation
is not GitHub Enterprise artifact attestation or deployment authority.
The existing owner publication plan must still be explicitly aligned to
the new native observer identity and exact enrolled control SHA before any
write; no fallback to pretending it is ordinary quarj0 reader or a source
repository hosted run.

### Native independent observer enrollment (review-only)

The private runner budget probe failed before runner allocation; do not
dispatch again, spend money or broaden package permissions without separate
owner authorization. No actual private workflow is installed by this review.
When approved native private Actions service is available, install only the
exact reviewed inert template in the existing private control repository.
Review its resulting actual private main revision and workflow bytes, and
independently record the GitHub repository ID, workflow ID, workflow SHA256,
and pinned public tools revision. The old empty private main revision
65710642... is explicitly invalid for native enrollment. Enrollment itself
authenticates the actual existing private workflow, exact reviewed template
bytes, active workflow ID, public tool commit and both current main refs
before creating the one-time local authority files.

Use the existing one-time owner-global enrollment with:
`observer_actor = github-actions:quarj0/hookstride-private-release-control`,
`control_revision = <actual reviewed installed private main SHA>`, and
`native_observer = {"repository_id":<int>,"workflow_id":<int>,"workflow_sha256":"<64 hex>","tools_revision":"<40 hex>"}`.
Ordinary separately authorized read actor enrollments require
`native_observer = null` and retain the original control revision.
The three keys remain independently enrolled and distinct: owner laptop,
trusted host history signer and independent authenticated verifier. The private
runner holds no signing key and receives only its own native Read package
token; the independent verifier's private signing key is never put in Actions.
Record the enrollment anchor outside the write workstation; never reset or
re-enroll after uncertainty.

For native pre-publication metadata observation, compose the observer document
in the independent verifier context using `--native-pins` (canonical JSON
of the four enrolled native pins), `--control-revision`, and the actual
`--native-run`, `--native-attempt`, `--native-job`, `--native-artifact`
identifiers, in addition to the existing challenge, separately verified host
proof/signature and ACL review. No caller-supplied native receipt or inventory
file is accepted in this CLI mode: it performs the authenticated native REST
verification itself and embeds that result in the observer document. Sign it
with the separately enrolled observer key. The owner document also requires
the actual private revision; the writer checks both main refs before and after
publication against fixed enrollment. The writer verifies the observer's
signature and all native receipt pins, IDs, hashes, schema, freshness and the
exact independently re-read package inventory. The writer independently
re-fetches authenticated native run/log/artifact evidence both before typed
approval and immediately before reserving, compares every immutable receipt
field with the signed observer result and rechecks freshness after the reads. A native run is not by itself
an owner signature, publication grant, or deployment grant. Fresh independent
host and observer proof expire after 15 minutes. Postpublication native
bridge-proof receipt still needs the separately approved authenticated
observer and final trusted deployment admission, not an owner assertion.

The owner-only base metadata exporter can prepare the two exact original raw
manifest/config documents without granting the old production package to the
observer. Use the separately approved exclusive retained-store launcher mode
`export-exclusive-retained-base-metadata-only` generated by
`prepare_retained_publication_launcher.py --launcher --metadata-export`.
The launch arguments are reviewed current public source SHA,
`owner-confirmed-isolated-store-exclusive`, a new empty canonical owner-private
0700 directory under `/home/quarjo/.config/hookstride-release/`, and
`owner-approved-private-metadata-export-only`. It re-verifies the retained
image and writes only `base.manifest` and `base.config` mode 0600 with
no overwrite, exact original hashes, seven ordered layers and bounded base64
size. It prints hashes/sizes only. Never paste these raw metadata bytes in
chat, logs, artifacts, public source or repository history. They may contain
private image configuration values. A separate owner-approved secret transfer
to the private controller (only when the native bridge-proof run is actually
available) is required, and is not performed by this tool. No actual export,
private workflow install, key enrollment, package publication or deployment
was executed by this review candidate.
