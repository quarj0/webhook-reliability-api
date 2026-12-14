# Python SDK release

This runbook is only for the MIT-licensed `hookstride-sdk` Python package, not the Hookstride CLI.

1. Require the Python SDK CI and Publish Hookstride Python SDK build jobs to pass for the release candidate. The workflow builds the wheel and sdist, checks the distribution metadata, and runs protocol tests against the wheel installed offline. A push or blank release input only validates.
2. In PyPI, configure a Trusted Publisher for project `hookstride-sdk` (a **pending** publisher if the project has not previously been published): GitHub owner `quarj0`, repository `webhook-reliability-api`, workflow `publish-hookstride-python-sdk.yml`, and environment `pypi-sdk`. In GitHub, create the matching environment and restrict it to the protected main branch. Keep publication credentials out of Git and do not reuse the CLI's publisher.
3. After review, create a stable GitHub release `python-sdk-v<VERSION>` whose tag points to an exact tested commit on main and matches `sdk/python/pyproject.toml`. The repository stays private; the package build includes only SDK distribution contents.
4. From main, the repository owner dispatches **Publish Hookstride Python SDK** with that exact tag. The publishing job can upload only the tested workflow-run artifact. An optional Discord notification runs only after successful upload, using the Python SDK name and PyPI release link.
5. Verify both registry files and install `hookstride-sdk==<VERSION>` from PyPI in a clean environment. Verify the public import `from hookstride import Hookstride, verify_delivery`. Only then change public docs from source preview to published installation instructions.

Do not retry an upload following an ambiguous result before checking the registry. A partially published version requires individual artifact verification; do not silently replace it.
