"""Durable coordinator for a separately reviewed production host adapter.

No Docker commands, credentials, network mutations, or production entrypoint
are supplied here. A real adapter must enforce graceful drain, exact container
identity, private networking and the existing managed-route transaction.
"""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from production_candidate_admission import GO_IMAGES, IMAGE

ROLES = ("worker", "delivery-recovery", "beat")
RECOVERY_ROLE = "delivery-recovery"


def stop_order(roles):
    # Drain other singletons first. Keep recovery sweeping until immediately
    # before its replacement starts, without ever overlapping generations.
    return (*[role for role in reversed(roles) if role != RECOVERY_ROLE], RECOVERY_ROLE)


def start_order(roles):
    return (RECOVERY_ROLE, *[role for role in roles if role != RECOVERY_ROLE])
# Version 2 applies to an already commissioned fleet, not the initial ownership handoff.
# Ordinary releases keep fixed-address infrastructure running. API replicas are
# prepared alongside the serving generation; only singleton consumers drain.
INGRESS_ROLES = ("go-api", "go-destination-probe")
SINGLETON_ROLES = ("go-worker", *ROLES)
RUNTIME_ROLES = (*INGRESS_ROLES, *SINGLETON_ROLES)
RETAINED_ROLES = ("go-database-gateway", "go-egress-proxy")
RUNTIME_FIELDS = {"schema_version", "images", "retained"}
API_IDS = {"api_ids"}
SHA = re.compile(r"[a-f0-9]{40}")
CONTAINER = re.compile(r"[a-f0-9]{64}")
MAX_BYTES = 8192


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "Duplicate journal field")
    return value


def plan_roles(plan):
    return RUNTIME_ROLES if plan.get("schema_version") == 2 else ROLES


def validate(plan):
    require(isinstance(plan, dict), "Invalid full-stack plan")
    base_fields = {
        "revision", "image", "run_id", "run_attempt", "old_revision",
        "old_slot", "new_slot", "old", "new", "gateway",
    }
    require(set(plan) in (
        base_fields, base_fields | RUNTIME_FIELDS, base_fields | RUNTIME_FIELDS | API_IDS,
    ),
            "Invalid full-stack plan fields")
    if set(plan) != base_fields:
        require(type(plan["schema_version"]) is int and plan["schema_version"] == 2,
                "Unsupported runtime journal version")
        images = plan["images"]
        require(isinstance(images, dict) and set(images) == {"django", *GO_IMAGES}
                and images["django"] == plan["image"], "Incomplete runtime image set")
        require(all(isinstance(images[role], str) and re.fullmatch(pattern, images[role])
                    for role, pattern in GO_IMAGES.items()), "Invalid Go runtime image identity")
    require(
        all(isinstance(plan[k], str) and SHA.fullmatch(plan[k])
            for k in ("revision", "old_revision"))
        and plan["revision"][:7] != plan["old_revision"][:7]
        and isinstance(plan["image"], str) and re.fullmatch(IMAGE, plan["image"])
        and all(type(plan[k]) is int and plan[k] > 0 for k in ("run_id", "run_attempt")),
        "Invalid full-stack release identity",
    )
    require(
        plan["new_slot"] == "hookstride-prod-private-candidate-" + plan["revision"][:7]
        and isinstance(plan["old_slot"], str)
        and re.fullmatch(
            r"hookstride-prod-private-(?:candidate|fallback|api)-" + plan["old_revision"][:7],
            plan["old_slot"],
        ), "Invalid managed slots",
    )
    ids = []
    for side in ("old", "new"):
        group = plan[side]
        require(isinstance(group, dict) and set(group) == set(plan_roles(plan)),
                "Incomplete service set")
        ids.extend(group.values())
    ids.append(plan["gateway"])
    if plan_roles(plan) == RUNTIME_ROLES:
        retained = plan["retained"]
        require(isinstance(retained, dict) and set(retained) == set(RETAINED_ROLES),
                "Missing stable infrastructure identities")
        ids.extend(retained.values())
        if "api_ids" in plan:
            api_ids = plan["api_ids"]
            require(isinstance(api_ids, dict) and set(api_ids) == {"old", "new"},
                    "Incomplete private Django API identities")
            ids.extend(api_ids.values())
    require(
        all(isinstance(i, str) and CONTAINER.fullmatch(i) for i in ids)
        and len(set(ids)) == len(ids), "Ambiguous container identities",
    )
    return plan


def _sync_parent(path):
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    """A private, bounded, fsync'd record; caller must hold the shared route lease."""

    def __init__(self, path):
        self.path = Path(path)
        parent = self.path.parent
        info = parent.lstat()
        require(
            parent.resolve() == parent.absolute() and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
            "Untrusted full-stack journal directory",
        )

    def exists(self):
        return os.path.lexists(self.path)

    def read(self):
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            require(
                stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077,
                "Untrusted full-stack journal",
            )
            data = stream.read(MAX_BYTES + 1)
        require(0 < len(data) <= MAX_BYTES, "Invalid journal size")
        value = json.loads(data, object_pairs_hook=unique)
        require(
            isinstance(value, dict) and set(value) == {"state", "plan"}
            and value["state"] in ("pending", "committed", "rolled-back"),
            "Invalid journal state",
        )
        validate(value["plan"])
        return value

    def _write(self, value, *, initial):
        data = (json.dumps(value, sort_keys=True) + "\n").encode()
        require(len(data) <= MAX_BYTES, "Full-stack journal exceeds limit")
        fd, temp = tempfile.mkstemp(prefix=".full-stack-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if initial:
                # Never replace an existing transaction, even a malformed one.
                os.link(temp, self.path)
                os.unlink(temp)
            else:
                os.replace(temp, self.path)
            _sync_parent(self.path)
        finally:
            Path(temp).unlink(missing_ok=True)

    def begin(self, plan):
        self._write({"state": "pending", "plan": validate(plan)}, initial=True)

    def finish(self, plan, state):
        require(state in ("committed", "rolled-back"), "Invalid terminal state")
        require(self.read() == {"state": "pending", "plan": plan}, "Journal changed")
        self._write({"state": state, "plan": plan}, initial=False)


def _restore(host, journal, plan):
    # Adapter methods MUST be idempotent and check exact identity and state.
    # Never force-kill a worker, touch a third container or discard its queue.
    host.validate_recovery(plan)
    if plan_roles(plan) == RUNTIME_ROLES:
        require(host.verify_retained(plan) is True, "Stable infrastructure changed")
        require(host.verify_previous_ingress(plan) is True, "Previous ingress is unavailable")
        host.restore_route(plan)
        for role in stop_order(SINGLETON_ROLES):
            host.ensure_stopped(role, plan["new"][role])
        for role in start_order(SINGLETON_ROLES):
            host.ensure_running(role, plan["old"][role], plan["new"][role])
        host.discard_candidate_ingress(plan)
    else:
        host.restore_route(plan)
        for role in stop_order(ROLES):
            host.ensure_stopped(role, plan["new"][role])
        for role in start_order(ROLES):
            host.ensure_running(role, plan["old"][role], plan["new"][role])
    require(host.verify_restored(plan) is True, "Rollback verification failed")
    journal.finish(plan, "rolled-back")


def _finish_committed_runtime(host, plan):
    """Retire inactive ingress only AFTER the durable commit.

    A crash or a failed drain here must never restore the old route: a
    previous ingress replica might already be stopped. Recovery retries
    this cleanup against exact IDs and leaves the committed journal in
    place until the serving generation and retirement are both verified.
    """
    require(host.verify_release(plan) is True, "Committed runtime not healthy")
    require(host.verify_retained(plan) is True, "Stable infrastructure changed")
    host.retire_previous_ingress(plan)
    require(host.verify_release(plan) is True, "Serving runtime changed during retirement")
    require(host.verify_ingress_retired(plan) is True, "Previous ingress still running")


def apply(host, journal, plan, *, approved_revision):
    """Apply only after a real adapter proves a reviewed full-stack plan.

    Adapter contract: lock() shares the existing route writer lock;
    require_recovery_fence() proves automatic writers refuse a pending journal
    and crash recovery is installed; validate_prepared() checks fresh admission,
    no migrations, all old/new identities and profiles, unchanged healthy
    gateway compatibility, and old API readiness. ensure_stopped() must use
    bounded graceful drainage and never force-kill. ensure_running() checks
    its peer is stopped, preserves network/IP isolation, and proves readiness.
    verify_new_services() includes worker and singleton health; switch_route()
    rechecks exact main/run/attempt immediately before the journaled switch.
    verify_release() includes both origin and public checks. All checks must
    raise or return explicit True as applicable, never assume missing evidence.
    """
    validate(plan)
    if plan_roles(plan) == RUNTIME_ROLES:
        require(getattr(host, "supports_runtime_v2", False) is True,
                "Host adapter has not been commissioned for the complete runtime set")
    require(approved_revision == plan["revision"], "Exact operator approval required")
    with host.lock():
        require(not journal.exists(), "Existing full-stack journal requires reconciliation")
        require(host.require_recovery_fence() is True, "Missing recovery fence")
        require(host.validate_prepared(plan) is True, "Full-stack preflight refused")
        journal.begin(plan)
        try:
            if plan_roles(plan) == RUNTIME_ROLES:
                require(host.verify_retained(plan) is True, "Stable infrastructure changed")
                require(host.verify_previous_ingress(plan) is True, "Previous ingress unavailable")
                host.start_candidate_ingress(plan)
                require(host.verify_candidate_ingress(plan) is True, "Candidate ingress not ready")
                require(host.verify_previous_ingress(plan) is True, "Previous ingress unavailable")
                roles = SINGLETON_ROLES
            else:
                roles = ROLES
            for role in stop_order(roles):
                host.ensure_stopped(role, plan["old"][role])
            for role in start_order(roles):
                host.ensure_running(role, plan["new"][role], plan["old"][role])
            require(host.verify_new_services(plan) is True, "New service health failed")
            if plan_roles(plan) == RUNTIME_ROLES:
                require(host.verify_retained(plan) is True, "Stable infrastructure changed")
                require(host.verify_candidate_ingress(plan) is True, "Candidate ingress not ready")
            host.switch_route(plan)
            require(host.verify_release(plan) is True, "Release verification failed")
        except Exception:
            # An interrupted or failed rollback keeps the pending journal.
            _restore(host, journal, plan)
            raise
        journal.finish(plan, "committed")
        if plan_roles(plan) == RUNTIME_ROLES:
            # Deliberately outside the rollback try/except and after fsync.
            _finish_committed_runtime(host, plan)
        return "committed"


def recover(host, journal):
    """Restore an interrupted uncommitted transaction without GitHub access.

    A terminal journal is verified, not rewritten. A pending journal is never
    silently adopted as successful even if the new route is currently serving.
    """
    with host.lock():
        require(host.require_recovery_fence() is True, "Missing recovery fence")
        record = journal.read()
        plan, state = record["plan"], record["state"]
        if plan_roles(plan) == RUNTIME_ROLES:
            require(getattr(host, "supports_runtime_v2", False) is True,
                    "Runtime recovery requires the commissioned adapter")
        if state == "pending":
            _restore(host, journal, plan)
            return "rolled-back"
        if state == "committed" and plan_roles(plan) == RUNTIME_ROLES:
            _finish_committed_runtime(host, plan)
            return state
        check = host.verify_release if state == "committed" else host.verify_restored
        require(check(plan) is True, "Terminal journal disagrees with live state")
        return state

