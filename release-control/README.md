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

## One-off recovery of the known partial scratch initialization

The second scratch push left exactly one private untagged provenance manifest:
version ID 1847611225, digest
sha256:80a9c2aa41d1f4b8e3731fe5dcc3352b3e1d9338eeb8786247cf236474888af8.
It did not establish a usable marker. The original initializer correctly
refuses any existing package. Never delete the version or retry initialization.

Owner only: navigate to your GitHub profile Packages, select
hookstride-production-django-legacy-bridge, select Connect repository and
choose quarj0/hookstride-private-release-control (private). Before any marker
recovery, inspect Package settings: keep private visibility; independently
verify that only authorized private access exists and no public source
repository Actions grant or inherited public access exists. Do not alter
visibility or grant public repository access. See GitHub's
[connecting packages guide](https://docs.github.com/en/packages/learn-github-packages/connecting-a-repository-to-a-package)
and [granular access guide](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility).

After review and explicit scratch-only authorization, run the pinned archived
recovery script with four exact arguments: recover-exact-partial-scratch-marker-only,
owner-reviewed-private-granular-access, reviewed source main SHA
78ba77c7623fb81450b712bd817474b2a7e7926b, reviewed control main SHA
65710642f8e2821c20c8d7652a41df6fb892ccb9. Owner must guarantee exclusive
package mutation during this procedure; registry API does not offer a CAS
lock. The script aborts for any different version/permissions/repo state,
rechecks before push, uses one unique scratch tag and content, explicitly
disables provenance/SBOM only for this non-runtime marker, requires one
single-image manifest, independently compares digest/tag and exact versions
before/after, and proves anonymous access denied. The existing untagged
version remains. Any failure after push is uncertain write completion: stop
and re-read metadata, never rerun or overwrite. This is not a runtime
publication, deletion, permission grant or admission pathway.
