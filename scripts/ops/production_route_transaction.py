"""Transactional managed Traefik switch; no container or migration control.

The caller must hold the production cutover lock before reading the baseline,
must prove schema, runtime and fallback compatibility, and must provide an
identity-aware origin and public health check. Keep the journal until the
controller reconciles it; do not automatically start another release.
"""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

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


def _atomic_route(path, current, replacement):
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


def cutover(route, journal, expected, candidate, check):
    """Switch to a preverified slot, or restore the exact old route.

    check(slot) returns True only after repeated identity-aware origin and public
    probes. The previous slot must already be a compatible rollback target.
    On interruption the saved journal and observed route are needed; this
    implementation will not silently overwrite an incomplete transaction.
    """
    route, journal = Path(route), Path(journal)
    if journal.resolve().is_relative_to(route.parent.resolve()):
        raise ValueError("Journal must be outside proxy configuration")
    before, _ = _read_route(route)
    if identify(before) != expected or expected == candidate:
        raise ValueError("Unexpected current route or redundant cutover")
    after = encode(candidate)
    if check(expected) is not True:
        raise RuntimeError("Existing slot did not pass identity checks")
    journal.mkdir(mode=0o700)
    _dirsync(journal.parent)
    _persist(journal, "before.json", before)
    _persist(journal, "candidate.json", after)
    try:
        _atomic_route(route, before, after)
        if check(candidate) is not True:
            raise RuntimeError("Candidate did not pass public and origin checks")
    except Exception:
        current, _ = _read_route(route)
        if current == after:
            _atomic_route(route, after, before)
        elif current != before:
            raise RuntimeError("Third route state detected; preserve journal and both slots") from None
        if check(expected) is not True:
            raise RuntimeError("Previous route restored but not verified; preserve both slots") from None
        _persist(journal, "rolled-back", b"\n")
        raise RuntimeError("Candidate refused; previous route verified") from None
    _persist(journal, "committed", b"\n")


def reconcile(route, journal, check):
    """Reconcile an interrupted transaction under the same production lock.

    An uncommitted candidate is never adopted after a crash. A committed or
    rolled-back journal must match the expected route and can only be checked,
    not silently rewritten after a later operator action.
    """
    route, journal = Path(route), Path(journal)
    if journal.resolve().is_relative_to(route.parent.resolve()):
        raise ValueError("Journal must be outside proxy configuration")
    before, _ = _read_route(journal / "before.json")
    after, _ = _read_route(journal / "candidate.json")
    previous, proposed = identify(before), identify(after)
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
        _atomic_route(route, after, before)
    if check(previous) is not True:
        raise RuntimeError("Restored route failed recovery checks; preserve both slots")
    _persist(journal, "rolled-back", b"\n")
    return "rolled-back"
