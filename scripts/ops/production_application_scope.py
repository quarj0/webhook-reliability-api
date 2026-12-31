"""Classify application releases without per-feature host allowlists.

This is a source-scope check, not authorization to migrate a database, change
host infrastructure, or install a new controller. The caller must still verify
immutable CI/image receipts, migration/Go manifests, and runtime compatibility.
"""
from pathlib import PurePosixPath
import re

_GO_FORWARD = re.compile(r"dataplane/production_[a-z0-9_]{3,100}\.sql")
_MIGRATION = re.compile(r"apps/[A-Za-z0-9_]+/migrations/(?:__init__|[0-9][A-Za-z0-9_]*)\.py")
_ASSETS = (".py", ".html", ".css", ".js", ".json", ".txt", ".po", ".mo",
           ".svg", ".png", ".jpg", ".woff", ".woff2", ".yaml", ".yml")
_SOURCE_ONLY = ("docs/", "tests/", "frontend/", "scripts/ci/", "scripts/ops/",
                "ops/", "examples/", ".github/workflows/")
_ROOT_SOURCE = frozenset({"README.md", "pyproject.toml", "uv.lock"})


def _safe(path):
    if not isinstance(path, str) or not path or len(path) > 512:
        return False
    p = PurePosixPath(path)
    return (not p.is_absolute() and ".." not in p.parts and p.as_posix() == path
            and "\\" not in path and not any(ord(c) < 32 for c in path))


def application_scope(paths, *, verified_go_paths=()):
    """Return whether the diff is eligible for the existing guarded runtime.

    A caller supplies the exact Go SQL paths already validated against the
    protected forward manifest. Django migrations are separately checked for
    immutable history and an approved forward manifest before any write.
    Unknown infrastructure and build/deployment definitions fail closed.
    """
    paths = set(paths)
    verified = set(verified_go_paths)
    if not paths or not all(_safe(p) for p in paths):
        return False
    required = {p for p in paths if _GO_FORWARD.fullmatch(p)}
    if required != verified:
        return False
    for path in paths:
        parts = PurePosixPath(path).parts
        # Never implicitly roll out host configuration or credential files.
        if any(p.startswith(".env") or p in {"Dockerfile", "compose.yml", "compose.yaml"}
               or p.startswith("docker-compose") for p in parts):
            return False
        if path in verified:
            continue
        if "/migrations/" in path:
            if not _MIGRATION.fullmatch(path):
                return False
            continue
        if path in _ROOT_SOURCE:
            continue
        if path.startswith(("apps/", "config/")):
            if not path.endswith(_ASSETS):
                return False
            continue
        if path.startswith("dataplane/"):
            if (path.endswith(".go") or path in ("dataplane/go.mod", "dataplane/go.sum")
                    or path.endswith(_ASSETS) or path.endswith("_draft.sql")):
                continue
            return False
        if path in {".github/workflows/ci.yml", ".github/workflows/coolify.yml"}:
            return False
        if path.startswith(_SOURCE_ONLY):
            # These files are not installed as the host controller. A change to
            # that controller still requires the separate operator install.
            continue
        return False
    return True
