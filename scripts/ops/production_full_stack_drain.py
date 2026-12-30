"""Bounded graceful service shutdown primitives for a reviewed host adapter.

Caller must hold the production writer lease, have persisted the full-stack
journal, and verified the container identity and process profile. This module
does not provide an apply CLI, network transfer, or route changes.
"""
import re
import time

CONTAINER = re.compile(r"[0-9a-f]{64}")
ROLES = frozenset({"worker", "beat", "delivery-recovery"})
GO_PROJECT = "hookstride-go-production"
GO_ROLES = frozenset({"go-api", "go-worker", "go-destination-probe", "database-gateway"})


def roles_for_project(project):
    return GO_ROLES if project == GO_PROJECT else ROLES


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _inspect(engine, identity, role):
    require(isinstance(identity, str) and CONTAINER.fullmatch(identity),
            "Exact container ID required")
    require(role in roles_for_project(engine.project), "Unknown service role")
    obj = engine.inspect(identity)
    labels = obj["Config"]["Labels"]
    require(
        obj["Id"] == identity and labels.get("com.docker.compose.service") == role
        and labels.get("com.docker.compose.project") == engine.project
        and obj["State"].get("Restarting") is False
        and obj["State"].get("Dead") is False,
        "Unexpected service identity or state",
    )
    return obj


def _policy(obj):
    policy = obj["HostConfig"]["RestartPolicy"]
    require(
        policy["Name"] in ("no", "unless-stopped")
        and policy.get("MaximumRetryCount", 0) == 0,
        "Unsupported restart policy",
    )
    return policy["Name"]


def _drained(obj):
    state = obj["State"]
    return (
        state.get("Running") is False and state.get("Status") == "exited"
        and state.get("ExitCode") == 0 and state.get("OOMKilled") is False
        and not state.get("Error")
    )


def graceful_stop(engine, role, identity, *, timeout=120, poll=1, clock=time.monotonic,
                  sleep=time.sleep):
    """Disable automatic restarts and signal TERM exactly once per invocation.

    The engine exposes inspect(), set_restart_policy(), and signal_term().
    No docker stop/kill escalation is permitted. A timeout or nonzero exit
    leaves the service fenced and the journal pending. Recovery must observe
    the actual state rather than launch another consumer or forcibly restart.
    """
    def inspect():
        return _inspect(engine, identity, role)

    graceful_stop_verified(engine, identity, inspect, timeout=timeout, poll=poll,
                           clock=clock, sleep=sleep)


def graceful_stop_verified(engine, identity, inspect, *, timeout=120, poll=1,
                           clock=time.monotonic, sleep=time.sleep):
    """Drain an exact ID using a caller-supplied identity/profile verifier."""
    require(isinstance(identity, str) and CONTAINER.fullmatch(identity),
            "Exact container ID required")
    require(1 <= timeout <= 300 and 0 < poll <= 5, "Invalid drain bound")

    def checked():
        obj = inspect()
        require(obj["Id"] == identity and obj["State"].get("Restarting") is False
                and obj["State"].get("Dead") is False, "Unexpected drain identity or state")
        return obj

    obj = checked()
    require(_policy(obj) in ("no", "unless-stopped"), "Unexpected restart policy")
    state = obj["State"]
    if state.get("Status") == "created" and state.get("Running") is False:
        require(_policy(obj) == "no", "Prepared peer must have restart disabled")
        return
    if _policy(obj) != "no":
        engine.set_restart_policy(identity, "no")
    obj = checked()
    require(_policy(obj) == "no", "Restart fence did not take effect")
    if _drained(obj):
        return
    require(obj["State"].get("Running") is True, "Service did not exit cleanly")
    require(obj["State"].get("Paused") is False, "Cannot drain a paused service")
    engine.signal_term(identity)
    deadline = clock() + timeout
    while True:
        obj = checked()
        require(_policy(obj) == "no", "Restart fence changed during drain")
        if _drained(obj):
            return
        if obj["State"].get("Running") is not True:
            raise RuntimeError("Service exited without clean drain; preserve journal")
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError("Graceful drain incomplete; do not start replacement")
        sleep(min(poll, remaining))


def require_stopped_peer(engine, role, identity):
    """Recheck exact peer identity immediately before starting its replacement."""
    obj = _inspect(engine, identity, role)
    require_cleanly_stopped(obj)


def require_cleanly_stopped(obj):
    """Only an exited cleanly or never-started, restart-fenced peer is safe."""
    state = obj["State"]
    require(
        _policy(obj) == "no" and (
            _drained(obj) or (
                state.get("Status") == "created" and state.get("Running") is False
            )
        ),
        "Peer is not cleanly stopped and restart-fenced",
    )
