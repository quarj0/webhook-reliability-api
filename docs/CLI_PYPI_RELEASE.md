# Hookstride CLI — PyPI release checklist

The public CLI distribution is **hookstride-cli**. The executable is **hookstride**.
This is independent of deploying the Hookstride API or frontend.

## One-time registry setup

1. Sign in to PyPI and confirm `hookstride-cli` is available for this project.
2. At https://pypi.org/manage/account/publishing/, add a pending GitHub Trusted Publisher:
   - PyPI project: `hookstride-cli`
   - GitHub owner: `quarj0`
   - Repository: `webhook-reliability-api`
   - Workflow: `publish-hookstride-cli.yml`
   - GitHub environment: `pypi`
3. In GitHub repository **Settings → Environments**, configure `pypi`
   with required reviewer approval. Do not put a long-lived PyPI token in secrets.

## Every CLI release

1. Merge the reviewed CLI code and publishing workflow from `backend-dev` into
   `main` through your normal release process. (The first release needs this:
   `main` does not contain `cli/` yet.)
2. Confirm `cli/pyproject.toml` has the intended `version`, all tests pass,
   and the release workflow exists on `main`.
3. Create a tag `cli-vX.Y.Z` on a commit that is part of `main`. Publish a
   **non-prerelease GitHub Release** for that tag; don't release from a dev branch.
4. Review the `Publish Hookstride CLI` workflow's build, wheel smoke test,
   metadata checks, and publish approval. Trusted Publishing uses short-lived
   OIDC credentials, not a reusable API key.
5. Verify the published package on PyPI and smoke-test from a fresh environment:
   `uv tool install hookstride-cli`, `hookstride --version`,
   `hookstride --env production status`.
6. Update customer-facing docs to remove the pre-release note only after the
   package actually exists on PyPI.

Only tags matching the package version are eligible for publishing. A
`workflow_dispatch` run builds packages for validation but **cannot publish**
to PyPI. The release job checks that the tagged commit is an ancestor of
`main` before allowing any upload.

If the PyPI name is already reserved by another owner, choose and verify a
different distribution name **before** the first publish and update the
package metadata, workflow, and documentation together.
