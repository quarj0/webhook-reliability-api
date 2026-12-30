"""Exact first-launch route adapter; no production CLI or implicit cutover.

This deliberately reuses the ordinary protected route writer lease and atomic
replacement. A trusted concrete host adapter must separately prove immutable
container identity, callback isolation, DB/worker singleton and observations.
"""
import hashlib
import json
import re
from pathlib import Path

from production_route_transaction import RULE, _atomic_route, _read_route, encode, encode_runtime

CALLBACK = "/billing/webhooks/paystack/"
MAINTENANCE_ROUTER = "hsprod-fresh-maintenance"
RETRY_AFTER = "30"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _maintenance(slot, *, runtime, revision):
    model = json.loads(encode_runtime(slot) if runtime else encode(slot))
    http = model["http"]
    maintenance = "hookstride-prod-fresh-maintenance-" + revision[:7]
    require(re.fullmatch(r"hookstride-prod-fresh-maintenance-[0-9a-f]{7}", maintenance),
            "Invalid maintenance identity")
    http["routers"][MAINTENANCE_ROUTER] = {
        **RULE,
        "priority": 20000,
        "service": MAINTENANCE_ROUTER,
        "middlewares": ["hsprod-fresh-maintenance-headers"],
    }
    http["services"][MAINTENANCE_ROUTER] = {
        "loadBalancer": {"passHostHeader": True,
                         "servers": [{"url": f"http://{maintenance}:8080"}]},
    }
    http["middlewares"]["hsprod-fresh-maintenance-headers"] = {
        "headers": {"customResponseHeaders": {
            "Retry-After": RETRY_AFTER, "Cache-Control": "no-store",
        }},
    }
    return (json.dumps(model,indent=2)+"\n").encode()


def models(plan):
    old, new, rev = plan["old_slot"], plan["new_slot"], plan["candidate_revision"]
    require(old != new and new.endswith(rev[:7]), "Invalid route identity")
    return {
        "old": encode(old),
        "old-fenced": _maintenance(old,runtime=False,revision=rev),
        "new-fenced": _maintenance(new,runtime=True,revision=rev),
        "new": encode_runtime(new),
    }


def route_plan_hash(plan):
    value = {"models": {key:hashlib.sha256(v).hexdigest() for key,v in models(plan).items()},
             "callback": CALLBACK, "retry_after": RETRY_AFTER}
    raw=json.dumps(value,sort_keys=True,separators=(",",":")).encode()
    return hashlib.sha256(raw).hexdigest()


class FreshRoutes:
    """Route portion of the fresh-cutover adapter, under the existing lock.

    Observer callbacks are explicit proofs, not inferred from response status.
    The maintenance container is pinned to the candidate revision; the actual
    adapter must verify its immutable image, private network and responder
    both before initial fencing and through every subsequent fence. Public
    and origin observations include the exact old callback path and arbitrary
    mutation paths without submitting real customer/provider payloads.
    """

    def __init__(self, route, lease, plan, journal, observer):
        self.route = Path(route)
        self.lease = lease
        self.plan = plan
        self.journal = journal
        self.observer = observer
        self.lease.require(self.route)
        require(route_plan_hash(plan)==plan["route_plan_sha256"], "Route proof hash mismatch")
        self.models = models(plan)

    def current(self):
        self.lease.require(self.route)
        value, _ = _read_route(self.route)
        matches = [phase for phase,raw in self.models.items() if value == raw]
        require(len(matches)==1, "Unknown fresh route; preserve it")
        return matches[0]

    def _transition(self, allowed, target):
        current = self.current()
        require(current in allowed, "Unexpected fresh route phase")
        if current != target:
            _atomic_route(self.route,self.models[current],self.models[target],self.lease)
        require(self.current()==target,"Fresh route transition unverified")

    def _maintenance(self):
        require(self.observer.maintenance_identity(self.plan) is True, "Maintenance image drift")
        require(self.observer.maintenance_observed(self.plan,CALLBACK,RETRY_AFTER) is True,
                "Retryable public and origin maintenance not proven")

    def enter_retryable_maintenance(self):
        require(self.observer.maintenance_identity(self.plan) is True, "Maintenance image refused")
        self._transition(("old","old-fenced"),"old-fenced")
        self._maintenance()
        return True

    def switch_new_route_while_fenced(self):
        self._maintenance()
        require(self.observer.private_ready(self.plan,"new") is True,
                "Private new readiness refused")
        self._transition(("old-fenced","new-fenced"),"new-fenced")
        self._maintenance()
        return True

    def restore_old_route_while_fenced(self):
        require(self.observer.maintenance_identity(self.plan) is True, "Maintenance image refused")
        require(self.observer.new_writers_fenced(self.plan) is True, "New writes not excluded")
        # 'new' (public) is deliberately excluded, even when no known write.
        self._transition(("old","old-fenced","new-fenced"),"old-fenced")
        self._maintenance()
        return True

    def verify_old_rollback_route(self):
        current=self.current()
        if current=="old-fenced":
            self._maintenance()
        elif current=="old":
            require(self.observer.public_healthy(self.plan,"old") is True,
                    "Old public health refused")
        else:
            return False
        return self.observer.new_writers_fenced(self.plan) is True

    def _open(self, side, authority):
        self.journal.ensure_durable(self.plan,authority)
        require(self.observer.singleton_writer(self.plan,side) is True,
                "Exact singleton writer authority refused")
        require(self.observer.private_ready(self.plan,side) is True, "Private readiness refused")
        if side=="new":
            # No unsupported permanent extra router or old-reference fallthrough.
            # Real callback quarantine/evidence is an external host prerequisite.
            require(self.observer.callback_isolated(self.plan,CALLBACK) is True,
                    "Historical provider callback isolation unproven")
        if self.current()==side+"-fenced":
            self._maintenance()
        self._transition((side+"-fenced",side),side)
        require(self.observer.public_healthy(self.plan,side) is True, "Public health refused")
        return True

    def open_new_route(self):
        # An already opened deployment can be re-fenced and recovered forward.
        state = self.journal.read()["state"]
        return self._open("new", "opened" if state == "opened" else "committed")

    def open_old_route(self):
        return self._open("old","rollback-authorized")

    def fence_new_writes_for_forward_recovery(self):
        require(self.observer.maintenance_identity(self.plan) is True, "Maintenance image refused")
        self._transition(("new","new-fenced"),"new-fenced")
        self._maintenance()
        return True
