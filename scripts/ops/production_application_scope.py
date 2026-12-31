"""Classify application releases without per-feature host allowlists.

This is a source-scope check, not authorization to migrate a database, change
host infrastructure, or install a new controller. The caller must still verify
immutable CI/image receipts, migration/Go manifests and runtime compatibility.
"""
import re
from pathlib import PurePosixPath

_GO_FORWARD = re.compile(r"dataplane/production_[a-z0-9_]{3,100}\.sql")
_MIGRATION = re.compile(r"apps/[A-Za-z0-9_]+/migrations/(?:__init__|[0-9][A-Za-z0-9_]*)\.py")
_ASSETS = (".py", ".html", ".css", ".js", ".json", ".txt", ".po", ".mo",
           ".svg", ".png", ".jpg", ".woff", ".woff2", ".yaml", ".yml")
_SOURCE_ONLY = ("docs/", "tests/", "frontend/", "scripts/ci/", "examples/", ".github/workflows/")
_ROOT_SOURCE = frozenset({"README.md", "pyproject.toml", "uv.lock"})


def _safe(path):
    if not isinstance(path, str) or not path or len(path) > 512:
        return False
    p = PurePosixPath(path)
    return (not p.is_absolute() and ".." not in p.parts and p.as_posix() == path
            and "\\" not in path and not any(ord(c) < 32 for c in path))


def application_scope(paths, *, verified_go_paths=(), reviewed_settings=False, host_paths=()):
    """Check source scope after separately verified non-runtime exclusions.

    Django migrations and Go SQL retain their independent protected checks.
    Security-sensitive settings and ownership code retain the prior policy.
    """
    paths = set(paths)
    verified = set(verified_go_paths)
    host_paths = set(host_paths)
    if not paths or not all(_safe(p) for p in paths):
        return False
    required = {p for p in paths if _GO_FORWARD.fullmatch(p)}
    if required != verified:
        return False
    for path in paths:
        parts = PurePosixPath(path).parts
        if any(p.startswith(".env") or p in {"Dockerfile", "compose.yml", "compose.yaml"}
               or p.startswith("docker-compose") for p in parts):
            return False
        if path in verified:
            continue
        if "/migrations/" in path:
            if not _MIGRATION.fullmatch(path):
                return False
            continue
        if path.startswith("config/settings"):
            if path == "config/settings.py" and reviewed_settings:
                continue
            return False
        if path in _ROOT_SOURCE:
            continue
        if path.startswith(("apps/", "config/")):
            if (not path.endswith(_ASSETS)
                    or any(word in path.lower() for word in
                           ("authority", "handoff", "cutover", "go_managed"))):
                return False
            continue
        if path.startswith("dataplane/"):
            if (any(word in path.lower() for word in
                    ("authority", "handoff", "schema", "migration"))
                    or not (path.endswith(".go")
                            or path in ("dataplane/go.mod", "dataplane/go.sum"))):
                return False
            continue
        if path.startswith("scripts/ops/"):
            if path in host_paths or PurePosixPath(path).name.startswith("test_"):
                continue
            return False
        if path in {".github/workflows/ci.yml", ".github/workflows/coolify.yml"}:
            return False
        if path.startswith(_SOURCE_ONLY):
            continue
        return False
    return True
