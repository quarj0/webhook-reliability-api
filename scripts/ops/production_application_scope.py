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


# These are build-context contracts, not per-feature source pins. Changing
# either ignore file requires a separate infrastructure review.
IGNORE_BLOBS = {
    ".dockerignore": "23a5bc62e022823e80c965548aec94aa9f812910",
    "dataplane/.dockerignore": "201c23a696d6d4b83770f423e9a24967f4deb694",
}
BUILD_INPUT_BLOBS = {
    ".github/workflows/ci.yml": "94e6a4941faa180e997fec2ddc227f0c239d81ab",
    "scripts/ci/rootless-docker.sh": "15f7ff70d8185017f3ee13bf4b941f1f9bf506b8",
    "scripts/ci/production-go-images.sh": "4ec4a550ef4aaafc36b64eaa2aded4380677f673",
    "Dockerfile": "030c53719a0f18a074c4bca090744ca7e7b83950",
    "dataplane/Dockerfile": "fb42eb825f51794023ffa227077811dac1915062",
    "deploy/egress/Dockerfile.go-production": "a47a2d80a43c2528ce639653fc860fbf2e79ece8",
}
IGNORE_OVERRIDES = frozenset({
    "Dockerfile.dockerignore", "dataplane/Dockerfile.dockerignore",
    "deploy/egress/Dockerfile.go-production.dockerignore",
})
_DRAFT = re.compile(r"dataplane/[a-z0-9_]+_draft\.sql")


def build_isolation_candidates(paths):
    """Return paths excluded by the reviewed Django and Go build contexts."""
    result = set()
    for path in paths:
        if (not _safe(path) or any(p.startswith(".env") for p in PurePosixPath(path).parts)
                or path.lower().endswith((".pem", ".key", ".p12", ".pfx"))):
            continue
        if (path in IGNORE_BLOBS or path == "dataplane/render_observation_contract.py"
                or path.startswith("ops/reliability/cloudflare/")
                or (_DRAFT.fullmatch(path) and not _GO_FORWARD.fullmatch(path))):
            result.add(path)
    return result


def isolated_build_paths(paths, tree):
    """Only exclude files when both exact build-context contracts are present."""
    contracts = {**IGNORE_BLOBS, **BUILD_INPUT_BLOBS}
    executable = "scripts/ci/production-go-images.sh"
    if any(path in tree for path in IGNORE_OVERRIDES):
        return set()
    for path, sha in contracts.items():
        mode = "100755" if path == executable else "100644"
        if tree.get(path) != ("blob", mode, sha):
            return set()
    return build_isolation_candidates(paths)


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
