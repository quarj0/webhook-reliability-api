# Hookstride CLI — PyPI release checklist

The public CLI distribution is **hookstride-cli**. The executable is **hookstride**.
This is independent of deploying the Hookstride API or frontend.

## One-time registry setup

1. Sign in to PyPI and confirm ownership of `hookstride-cli` (0.3.1 is already published).
2. Verify the existing GitHub Trusted Publisher; add it only if missing:
   - PyPI project: `hookstride-cli`
   - GitHub owner: `quarj0`
   - Repository: `webhook-reliability-api`
   - Workflow: `publish-hookstride-cli.yml`
   - GitHub environment: `pypi`
3. Use the GitHub repository's `pypi` environment and preserve any configured
   review requirements. An environment name alone does not establish reviewer
   protection. Do not put a long-lived PyPI token in secrets.

## Every CLI release

1. Merge the reviewed CLI code and publishing workflow from `backend-dev` into
   `main` through your normal release process. Confirm the compatible production
   backend is deployed before publishing commands that depend on new endpoints.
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
6. Describe capabilities by version in the package README. Claim successful
   publication only after the package actually exists on PyPI and a fresh
   installation succeeds.

Only tags matching the package version are eligible for publishing. A
`workflow_dispatch` run with an empty release tag validates only. Providing an
existing stable release tag retries publication after the same checks; it does
not permit publication from an arbitrary development commit. The release job
checks that the tagged commit is an ancestor of `main` before allowing an upload.

If the PyPI name is already reserved by another owner, choose and verify a
different distribution name **before** the first publish and update the
package metadata, workflow, and documentation together.
