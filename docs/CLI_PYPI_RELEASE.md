# Hookstride CLI — stable release procedure

The distribution is **hookstride-cli**, and the executable is **hookstride**.
The first major stable release is **1.0.0**. CLI publication is independent of API and frontend deployment.

## Registry and access

- Confirm ownership or availability of the PyPI project after removal of the previous distribution. If the project itself was deleted, configure a pending Trusted Publisher if needed; do not assume the old configuration survived.
- Use the GitHub owner `quarj0`, repository `webhook-reliability-api`, workflow `publish-hookstride-cli.yml` and environment `pypi`. Check the environment's actual approval protections; its name alone provides no approval guarantee.
- Never store a long-lived PyPI token in the repository. Provenance may identify the publishing repository; it does not make the private repository public. Python wheels and source distributions themselves contain distributable code and are publicly inspectable.

## Release candidate checklist

1. Use a dedicated branch from main. Keep package metadata, runtime version and lockfile consistent. Check that the latest CLI is not overwritten by parallel development merges.
2. Require passing CLI tests and dependency audits on the exact candidate commit, including supported Python versions. Review command help, console behavior, credentials, output, and failure handling.
3. Inspect the actual wheel and source distribution, including their metadata and public description. Require clean installation of both and verify the executable version. Review the rendered public README and website/support instructions. Do not claim general availability of restricted previews.
4. Verify production API compatibility with a dedicated authorized test project, including read-only status and management, and controlled event delivery. Do not test against customer projects.
5. Record platform-specific installation and console smoke results on Linux, macOS and Windows. Linux CI alone does not establish cross-platform compatibility.
6. Obtain code and security review, resolve findings, and merge only after approval. Verify that the final main commit and compatible production backend pass required checks.

## Publish once

1. Run the Publish Hookstride CLI workflow on main with an empty release tag to validate only. Review the package description and validation logs.
2. After explicit owner approval, create the stable tag `cli-v1.0.0` on the reviewed main commit and publish the corresponding non-prerelease GitHub Release. This no longer triggers an automatic upload.
3. Explicitly dispatch Publish Hookstride CLI on main with the existing release tag. The workflow checks tag, version, stable release state and main ancestry, builds and validates the package, and requires byte-identical rebuilt distributions before OIDC upload. A digest mismatch blocks publication.
4. Approve the protected PyPI environment if configured. Verify the actual PyPI listing, provenance, wheel and source distribution, then install from PyPI in a fresh environment:
   `uv tool install hookstride-cli==1.0.0`, `hookstride --version`, `hookstride status`.
5. Record the public release only after successful upload and fresh installation. Do not publish intermediate versions or reuse an uploaded version; if publication partially fails, inspect registry state before any retry.

For later stable releases, use the same procedure with the intended version and matching tag.
