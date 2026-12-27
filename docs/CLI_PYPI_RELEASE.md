# Hookstride CLI — stable release procedure

The distribution is **hookstride-cli**, and the executable is **hookstride**.
CLI 1.2.0 is the currently published release. The next release must not be published until its exact production API and browser authorization page are available and verified.

## Registry and access

- Confirm ownership or availability of the PyPI project after removal of the previous distribution. If the project itself was deleted, configure a pending Trusted Publisher if needed; do not assume the old configuration survived.
- Use the GitHub owner `quarj0`, repository `webhook-reliability-api`, workflow `publish-hookstride-cli.yml` and environment `pypi`. Check the environment's actual approval protections; its name alone provides no approval guarantee.
- Never store a long-lived PyPI token in the repository. Provenance may identify the publishing repository; it does not make the private repository public. Python wheels and source distributions themselves contain distributable code and are publicly inspectable.

## Release candidate checklist

1. Use a dedicated branch from main. Keep package metadata, runtime version and lockfile consistent. Check that the latest CLI is not overwritten by parallel development merges.
2. Require passing CLI tests and dependency audits on the exact candidate commit, including supported Python versions. Review command help, console behavior, credentials, output, and failure handling.
3. Inspect the actual wheel and source distribution, including their metadata and public description. Require clean installation of both and verify the executable version. Review the rendered public README and website/support instructions. Do not claim general availability of restricted previews.
4. Verify production and development API compatibility with a dedicated authorized test workspace/project and receiver, including read-only status and management, one-time browser approval, logout/revocation, and controlled event delivery. The packaged hookstride auth login must open the official page without terminal password/OTP input or copied management tokens. Test a fresh installed wheel using an owner-selected disposable fixture; do not test against customer projects or share credentials. Browser authorization requires a supported owner-only POSIX credential store, with managed environment credentials as the explicit fallback on other systems.
5. For the browser authorization migration rollout, keep already-applied migration identities immutable. The new purpose column must not become visible to legacy writers without its persistent database default. Apply device migrations 0018, 0019 and 0021 (and the reviewed dependency join, if applicable) in one protected outer PostgreSQL transaction, with exact old-writer/concurrent DDL proof and rollback on failure. Do not apply 0018 alone to live legacy writers.
6. Record platform-specific installation and console smoke results on Linux, macOS and Windows. Linux CI alone does not establish cross-platform compatibility.
7. Obtain code and security review, resolve findings, and merge only after approval. Verify that the final main commit and compatible production backend pass required checks.

## Publish once

1. Run the Publish Hookstride CLI workflow on main with an empty release tag to validate only. Review the package description and validation logs.
2. After explicit owner approval, create the stable tag matching the reviewed package version (for example, `cli-v1.3.0`) on the reviewed main commit and publish the corresponding non-prerelease GitHub Release. This no longer triggers an automatic upload.
3. Explicitly dispatch Publish Hookstride CLI on main with the existing release tag. The workflow checks tag, version, stable release state and main ancestry, builds and validates the package, and requires byte-identical rebuilt distributions before OIDC upload. For the browser-login release, it also verifies both canonical API v2 health endpoints, all four POST-only device authorization route guards using unauthenticated GET requests, and both official browser authorization pages, before building and immediately before uploading. These probes never create a grant or sign in. A digest or readiness mismatch blocks publication.
4. Approve the protected PyPI environment if configured. Verify the actual PyPI listing, provenance, wheel and source distribution, then install from PyPI in a fresh environment:
   `uv tool install hookstride-cli`, `hookstride --version` (must match the released version), `hookstride status`. A version pin is optional for exact reproducibility, not the ordinary installation instruction.
5. Record the public release only after successful upload and fresh installation. Do not publish intermediate versions or reuse an uploaded version; if publication partially fails, inspect registry state before any retry.

For later stable releases, use the same procedure with the intended version and matching tag.

Do not publish before the owner-approved release date or announce to Discord unless separately approved. The currently installed older CLI remains unaffected until the actual new release is verified in PyPI.
