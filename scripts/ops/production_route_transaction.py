"""Transactional managed Traefik switch; no container or migration control.

The caller must hold the production cutover lock before reading the baseline,
must prove schema, runtime and fallback compatibility, and must provide an
identity-aware origin and public health check. Keep the journal until the
controller reconciles it; do not automatically start another release.
"""
import fcntl
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

PRODUCTION_ROUTE = Path("/data/coolify/proxy/dynamic/hookstride-production-api-cutover.yaml")
PRODUCTION_LOCK = Path("/root/.config/hookstride/production-traffic-cutover.lock")


class RouteLease:
    """Capability for the one writer of a protected route.

    Only processes using the agreed host lock are serialized. A privileged
    operator must stop the controller and acquire the same lock before any
    recovery write; a root process ignoring it is not a supported route writer.
    """
    def __init__(self, route, fd):
        self.route, self._fd = route, fd

    def require(self, route):
        if self._fd is None or Path(route).resolve() != self.route:
            raise RuntimeError("The managed route requires its active writer lease")


@contextmanager
def writer_lease(route, lock):
    route, lock = Path(route), Path(lock)
    if route.is_symlink():
        raise ValueError("The managed route must not be a symlink")
    route = route.resolve()
    if route == PRODUCTION_ROUTE and lock.absolute() != PRODUCTION_LOCK:
        raise ValueError("Production switch must share the operator's lock")
    parent = lock.parent.stat()
    if (parent.st_uid != os.geteuid() or parent.st_mode & 0o022 or lock.parent.is_symlink()):
        raise ValueError("Untrusted writer lock directory")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    lease = RouteLease(route, fd)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or info.st_mode & 0o077
        ):
            raise ValueError("Untrusted writer lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield lease
    finally:
        lease._fd = None
        os.close(fd)


ROUTER = "hsprod-cutover"
REV = "X-Hookstride-API-Release"
SLOT = re.compile(r"hookstride-prod-private-(?:candidate|fallback|api)-([0-9a-f]{7})")
RULE = {
    "entryPoints": ["https"],
    "rule": 'Host("api.hookstride.com") && PathPrefix("/")',
    "priority": 10000,
    "service": ROUTER,
    "middlewares": ["gzip-no-media@docker", "hsprod-revision"],
    "tls": {"certResolver": "letsencrypt"},
}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate route key")
    return result


def _model(slot):
    match = SLOT.fullmatch(slot)
    if not match:
        raise ValueError("Invalid managed slot")
    return {"http": {
        "routers": {ROUTER: RULE},
        "middlewares": {"hsprod-revision": {"headers": {"customResponseHeaders": {REV: match[1]}}}},
        "services": {ROUTER: {"loadBalancer": {"passHostHeader": True,
                                              "servers": [{"url": f"http://{slot}:8000"}]}}},
    }}


def identify(config):
    try:
        model = json.loads(config, object_pairs_hook=_unique)
        url = model["http"]["services"][ROUTER]["loadBalancer"]["servers"][0]["url"]
        match = re.fullmatch(r"http://([a-z0-9-]+):8000", url)
        if not match or model != _model(match[1]):
            raise ValueError("Unrecognized managed route")
        return match[1]
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Unrecognized managed route") from exc


def encode(slot):
    return (json.dumps(_model(slot), indent=2) + "\n").encode()


def runtime_model(slot, *, hide_data_plane=False):
    """One strict configuration for both data and control plane ingress.

    Only documented public Go prefixes are routed to Go. Private dashboard
    and billing routes remain on Django. The Go target is generation-specific,
    never a shared Compose alias. Initial commissioning is a separate gate.
    """
    model = _model(slot)
    revision = SLOT.fullmatch(slot)[1]
    go_slot = "hookstride-prod-managed-go-api-" + revision
    http = model["http"]
    name = "hsprod-go-cutover"
    http["routers"][name] = {
        **RULE,
        "rule": ('Host("api.hookstride.com") && '
                 '(PathPrefix("/api/v2/") || PathPrefix("/ingest/v2/") || '
                 'PathPrefix("/go/"))'),
        "priority": 10001,
        "service": name,
    }
    http["services"][name] = {
        "loadBalancer": {"passHostHeader": True, "servers": [{"url": f"http://{go_slot}:8088"}]},
    }
    if hide_data_plane:
        # Strip the implementation marker only at the public edge. Internal
        # Go clients and readiness keep their strict runtime identity checks.
        middleware = "hsprod-go-public-headers"
        http["routers"][name]["middlewares"] = [*RULE["middlewares"], middleware]
        http["middlewares"][middleware] = {
            "headers": {"customResponseHeaders": {"X-Hookstride-Data-Plane": ""}},
        }
    return model


def encode_runtime(slot, *, hide_data_plane=False):
    # The legacy default preserves exact historical fresh-launch route hashes.
    model = runtime_model(slot, hide_data_plane=hide_data_plane)
    return (json.dumps(model, indent=2) + "\n").encode()


def identify_runtime(config):
    """Refuse unknown paths, mixed revisions, aliases and third-party targets."""
    try:
        model = json.loads(config, object_pairs_hook=_unique)
        url = model["http"]["services"][ROUTER]["loadBalancer"]["servers"][0]["url"]
        match = re.fullmatch(r"http://([a-z0-9-]+):8000", url)
        if not match or model not in (
            runtime_model(match[1]), runtime_model(match[1], hide_data_plane=True),
        ):
            raise ValueError("Unrecognized managed runtime route")
        return match[1]
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Unrecognized managed runtime route") from exc


def runtime_hides_data_plane(config):
    slot = identify_runtime(config)
    model = json.loads(config, object_pairs_hook=_unique)
    return model == runtime_model(slot, hide_data_plane=True)


def _dirsync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_route(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_mode & 0o022:
            raise ValueError("Unexpected managed route permissions")
        value = stream.read(16_385)
        if not 0 < len(value) <= 16_384:
            raise ValueError("Unexpected managed route size")
        return value, meta


def _atomic_route(path, current, replacement, lease):
    lease.require(path)
    observed, meta = _read_route(path)
    if observed != current:
        raise ValueError("Managed route changed unexpectedly")
    # Use an ignored file extension so neither temporary content nor journal
    # is interpreted by Traefik.
    fd, tmp = tempfile.mkstemp(prefix=".hookstride-route-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if (os.geteuid(), os.getegid()) != (meta.st_uid, meta.st_gid):
                os.fchown(stream.fileno(), meta.st_uid, meta.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(meta.st_mode))
            stream.write(replacement)
            stream.flush()
            os.fsync(stream.fileno())
        observed, latest = _read_route(path)
        if observed != current or (meta.st_dev, meta.st_ino) != (latest.st_dev, latest.st_ino):
            raise ValueError("Managed route changed before replacement")
        os.replace(tmp, path)
        _dirsync(path.parent)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _persist(journal, name, data):
    fd = os.open(journal / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    _dirsync(journal)


def cutover(route, journal, expected, candidate, check, *, lease, before_switch=None,
            runtime=False):
    """Switch to a preverified slot, or restore the exact old route.

    check(slot) returns True only after repeated identity-aware origin and public
    probes. The previous slot must already be a compatible rollback target.
    On interruption the saved journal and observed route are needed; this
    implementation will not silently overwrite an incomplete transaction.
    """
    route, journal = Path(route), Path(journal)
    if not isinstance(lease, RouteLease):
        raise RuntimeError("A managed writer lease is required")
    lease.require(route)
    if journal.resolve().is_relative_to(route.parent.resolve()):
        raise ValueError("Journal must be outside proxy configuration")
    before, _ = _read_route(route)
    route_identity = identify_runtime if runtime else identify
    if route_identity(before) != expected or expected == candidate:
        raise ValueError("Unexpected current route or redundant cutover")
    after = encode_runtime(candidate, hide_data_plane=True) if runtime else encode(candidate)
    if check(expected) is not True:
        raise RuntimeError("Existing slot did not pass identity checks")
    if os.path.lexists(journal):
        raise FileExistsError("A managed route journal already exists")
    # Publish a complete journal in one operation. A crash while preparing
    # either snapshot leaves the route untouched and no pending transaction.
    with tempfile.TemporaryDirectory(prefix=".preparing-rollout-", dir=journal.parent) as staging:
        prepared = Path(staging) / "journal"
        prepared.mkdir(mode=0o700)
        _persist(prepared, "before.json", before)
        _persist(prepared, "candidate.json", after)
        if before_switch is not None:
            before_switch()
        os.rename(prepared, journal)
        _dirsync(journal.parent)
    try:
        _atomic_route(route, before, after, lease)
        if check(candidate) is not True:
            raise RuntimeError("Candidate did not pass public and origin checks")
    except Exception:
        current, _ = _read_route(route)
        if current == after:
            _atomic_route(route, after, before, lease)
        elif current != before:
            raise RuntimeError(
                "Third route state detected; preserve journal and both slots",
            ) from None
        if check(expected) is not True:
            raise RuntimeError(
                "Previous route restored but not verified; preserve both slots",
            ) from None
        _persist(journal, "rolled-back", b"\n")
        raise RuntimeError("Candidate refused; previous route verified") from None
    _persist(journal, "committed", b"\n")


def reconcile(route, journal, check, *, lease, runtime=False):
    """Reconcile an interrupted transaction under the same production lock.

    An uncommitted candidate is never adopted after a crash. A committed or
    rolled-back journal must match the expected route and can only be checked,
    not silently rewritten after a later operator action.
    """
    route, journal = Path(route), Path(journal)
    if not isinstance(lease, RouteLease):
        raise RuntimeError("A managed writer lease is required")
    lease.require(route)
    if journal.resolve().is_relative_to(route.parent.resolve()):
        raise ValueError("Journal must be outside proxy configuration")
    before, _ = _read_route(journal / "before.json")
    after, _ = _read_route(journal / "candidate.json")
    route_identity = identify_runtime if runtime else identify
    previous, proposed = route_identity(before), route_identity(after)
    if previous == proposed:
        raise ValueError("Journal describes identical slots")
    committed = (journal / "committed").exists()
    rolled_back = (journal / "rolled-back").exists()
    current, _ = _read_route(route)
    if committed and rolled_back:
        raise ValueError("Journal has inconsistent terminal markers")
    if committed or rolled_back:
        wanted, slot = (after, proposed) if committed else (before, previous)
        if current != wanted or check(slot) is not True:
            raise RuntimeError("Terminal journal disagrees with live route")
        return "committed" if committed else "rolled-back"
    if current not in (before, after):
        raise RuntimeError("Unrecognized route during recovery; preserve both slots")
    if current == after:
        _atomic_route(route, after, before, lease)
    if check(previous) is not True:
        raise RuntimeError("Restored route failed recovery checks; preserve both slots")
    _persist(journal, "rolled-back", b"\n")
    return "rolled-back"
