#!/usr/bin/env bash
# Local CLI validation, independent of GitHub Actions runner availability.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

echo "[1/5] Install/sync isolated CLI test dependencies"
uv sync --project cli --group dev

echo "[2/5] Static Python syntax check"
uv run --project cli python -m compileall -q cli/src cli/tests

echo "[3/5] Lint"
uv run --project cli ruff check cli/src cli/tests

echo "[4/5] Offline, mock-network tests (no live tokens)"
uv run --project cli pytest -c cli/pyproject.toml -q cli/tests

echo "[5/5] Command smoke tests"
uv run --project cli hookstride --version
uv run --project cli hookstride --help >/dev/null
uv run --project cli hookstride console --help >/dev/null
uv run --project cli hookstride --json config show

echo "CLI checks passed. No live account or payment data was modified."
