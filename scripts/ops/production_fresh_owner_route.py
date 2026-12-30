"""Owner-operated exact route phases and real host observations.

No database reset, backup restoration, container start/stop or credential edit
is performed here. The coordinator/owner must prove those and persist phase
authority first. Route changes use the existing protected writer lease.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from production_deploy_host import ProductionHost
from production_deploy_private import _docker, _inspect, _ready
from production_fresh_cutover import DEFERRED, Journal, fingerprint, validate
from production_fresh_initial_go import read_private_json
from production_fresh_routes import CALLBACK, FreshRoutes
from production_full_stack_docker import DockerEngine
from production_full_stack_drain import GO_PROJECT, require_cleanly_stopped
from production_full_stack_go import ingress_profile, worker_profile
from production_full_stack_host import RuntimeProductionHost
from production_full_stack_preflight import PROJECT
from production_route_transaction import PRODUCTION_LOCK, PRODUCTION_ROUTE, writer_lease

ID = re.compile(r"[0-9a-f]{64}")
DJANGO_ROLES = ("worker", "beat", "delivery-recovery")
GO_ROLES = ("go-api", "go-destination-probe", "go-worker")
HOST = "api.hookstride.com"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inventory_hash(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_inventory(plan, value):
    require(
        type(value) is dict
        and set(value)
        == {
            "old_active",
            "old_other",
            "quiescence_receipt_sha256",
            "provider_receipt_sha256",
            "postgres_container_id",
            "database_cluster_pin_sha256",
        }
        and inventory_hash(value) == plan["legacy_quiescence_proof_sha256"],
        "Exact owner quiescence inventory required",
    )
    active, other = value["old_active"], value["old_other"]
    require(
        type(active) is dict and set(active) == {"api", *DJANGO_ROLES} and type(other) is list,
        "Exact old writers required",
    )
    ids = [*active.values(), *other]
    require(
        all(type(v) is str and ID.fullmatch(v) for v in ids) and len(ids) == len(set(ids)),
        "Duplicate or invalid old writer IDs",
    )
    for name in ("quiescence_receipt_sha256", "provider_receipt_sha256",
                 "postgres_container_id", "database_cluster_pin_sha256"):
        require(
            type(value[name]) is str and ID.fullmatch(value[name]), "Exact owner receipt required"
        )
    return value


class OwnerRouteObserver:
    def __init__(self, plan, inventory):
        self.plan = plan
        self.inventory = validate_inventory(plan, inventory)
        self.app = DockerEngine(PROJECT)
        self.go = DockerEngine(GO_PROJECT)

    def cluster_matches(self):
        # Same owner-verified PostgreSQL container/admin context as the fixed
        # reset renderer, read-only and without granting pg_control access to app.
        identity=self.inventory["postgres_container_id"]
        query=("SELECT (SELECT oid FROM pg_database WHERE datname=current_database())"
               " || ':' || encode(sha256(convert_to(system_identifier::text,'UTF8')),'hex')"
               " FROM pg_catalog.pg_control_system() WHERE NOT pg_is_in_recovery();")
        cmd='exec psql -X -w -At -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" -d hookstride'
        result=_docker(["exec","-i",identity,"sh","-ec",cmd+" -c \"$1\"","sh",query])
        expected=str(self.plan["old_database_oid"])+":"+self.inventory["database_cluster_pin_sha256"]
        return result.decode().strip()==expected

    def _bound(self, plan):
        require(plan == self.plan, "Owner observation identity changed")

    def _name(self, role):
        return "hookstride-prod-managed-" + role + "-" + self.plan["candidate_revision"][:7]

    def _lookup(self, name):
        ids = (
            _docker(["ps", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$"])
            .decode()
            .splitlines()
        )
        require(len(ids) <= 1 and all(ID.fullmatch(i) for i in ids), "Ambiguous container name")
        return _inspect("container", ids[0]) if ids else None

    @staticmethod
    def _stopped(obj):
        if obj is None:
            return True
        try:
            require_cleanly_stopped(obj)
            return obj["State"].get("Dead") is False and obj["State"].get("Restarting") is False
        except ValueError:
            return False

    def _old_ids(self):
        return [*self.inventory["old_active"].values(), *self.inventory["old_other"]]

    def _image(self, obj, ref):
        image = _inspect("image", ref)
        return (
            ref in image.get("RepoDigests", [])
            and obj["Image"] == image["Id"]
            and image["Config"]["Labels"].get("org.opencontainers.image.revision")
            == self.plan["candidate_revision"]
        )

    def maintenance_identity(self, plan):
        self._bound(plan)
        name = "hookstride-prod-fresh-maintenance-" + plan["candidate_revision"][:7]
        obj = self._lookup(name)
        if obj is None or not self._image(obj, plan["images"]["django"]):
            return False
        cfg, hc = obj["Config"], obj["HostConfig"]
        prohibited = (
            "DATABASE",
            "PAYSTACK",
            "SECRET",
            "REDIS",
            "TOKEN",
            "PASSWORD",
            "HOOKSTRIDE_GO",
        )
        return (
            obj["State"]["Running"] is True
            and not obj["State"].get("Restarting")
            and cfg["Cmd"] == ["python", "-B", "scripts/ops/production_fresh_maintenance.py"]
            and set(obj["NetworkSettings"]["Networks"]) == {"coolify"}
            and cfg["Labels"].get("traefik.enable") == "false"
            and not any(
                entry.split("=", 1)[0].upper().startswith(prohibited)
                for entry in cfg.get("Env", [])
            )
            and hc["Privileged"] is False
            and hc["ReadonlyRootfs"] is True
            and not hc.get("PortBindings")
            and not hc.get("CapAdd")
            and "ALL" in (hc.get("CapDrop") or [])
            and not obj["Mounts"]
            and any(
                s in ("no-new-privileges", "no-new-privileges:true")
                for s in hc.get("SecurityOpt") or []
            )
        )

    def maintenance_observed(self, plan, callback, delay):
        self._bound(plan)
        require(callback == CALLBACK and delay == "30", "Unexpected maintenance probe")
        for origin in (False, True):
            for path in ("/api/v2/health/", CALLBACK, "/control/v2/me/"):
                args = [
                    "/usr/bin/curl",
                    "-q",
                    "--noproxy",
                    "*",
                    "--silent",
                    "--show-error",
                    "--max-time",
                    "8",
                    "--output",
                    "/dev/null",
                    "--write-out",
                    "%{http_code}\\n%header{retry-after}\\n%header{cache-control}\\n",
                ]
                if origin:
                    args += ["--resolve", HOST + ":443:127.0.0.1"]
                args += ["https://" + HOST + path]
                proc = subprocess.run(
                    args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
                    check=False,
                    env={"PATH":"/usr/bin:/bin","HOME":"/root"},
                )
                values = proc.stdout.decode().splitlines()
                if (
                    proc.returncode
                    or len(values) != 3
                    or values[:2] != ["503", delay]
                    or "no-store" not in values[2].lower()
                ):
                    return False
        return True

    def _database(self, side):
        slot = self.plan[side + "_slot"]
        script = (
            "import hashlib,json,os; from django.db import connection,transaction; "
            "from django.conf import settings; "
            "from apps.controlplane.models import BillingRecord; "
            "\nwith transaction.atomic(), connection.cursor() as c:\n"
            " c.execute('SET TRANSACTION READ ONLY')\n"
            ' c.execute("SELECT current_database(),(SELECT oid FROM pg_database '
            'WHERE datname=current_database())")\n'
            " database,oid=c.fetchone()\n"
            " billing_count=BillingRecord.objects.count()\n"
            " info=connection.connection.info\n"
            " if not connection.connection.pgconn.ssl_in_use or "
            "info.get_parameters().get(\"sslmode\")!=\"verify-full\":\n"
            "  raise RuntimeError(\"TLS required\")\n"
            " server=hashlib.sha256(json.dumps([info.host,info.port],"
            "separators=(\",\",\":\")).encode()).hexdigest()\n"
            "print(json.dumps({'database':database,'oid':oid,"
            "'billing_count':billing_count,'server':server,"
            "'paused':getattr(settings,'HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED',False),"
            "'legacy':getattr(settings,'LEGACY_WEBHOOK_API_ENABLED',True),"
            "'target':os.getenv('HOOKSTRIDE_GO_FLEET_TARGET_ID','')}))"
        )
        value = json.loads(
            _docker(["exec", slot, "python", "manage.py", "shell", "-c", script], 30)
            .decode()
            .splitlines()[-1]
        )
        require(
            value["database"] == self.plan[side + "_database"]
            and value["oid"] == self.plan[side + "_database_oid"]
            and value["server"] == self.plan["database_server_pin"],
            "Same database identity drift",
        )
        return value

    def private_ready(self, plan, side):
        self._bound(plan)
        obj = self._lookup(plan[side + "_slot"])
        if obj is None or not obj["State"]["Running"]:
            return False
        if side == "new" and not self._image(obj, plan["images"]["django"]):
            return False
        if side == "old" and obj["Image"] != plan["old_config"]:
            return False
        _ready(plan[side + "_slot"], runtime=side == "new")
        value = self._database(side)
        if side == "new":
            if not (
                value["paused"] is True
                and value["legacy"] is False
                and value["target"] == plan["new_target"]
            ):
                return False
            for role, check in (
                ("go-api", "check-health"),
                ("go-destination-probe", "check-probe-health"),
            ):
                obj = self._lookup(self._name(role))
                if (
                    obj is None
                    or not obj["State"]["Running"]
                    or not self._image(obj, plan["images"]["go"])
                ):
                    return False
                ingress_profile(self.go, role, obj, plan["candidate_revision"])
                _docker(["exec", obj["Id"], "/hookstride-data-plane", check], 10)
        else:
            _docker(
                [
                    "exec",
                    plan["old_slot"],
                    "python",
                    "manage.py",
                    "migrate",
                    "--check",
                    "--noinput",
                ],
                30,
            )
        return True

    def callback_isolated(self, plan, callback):
        self._bound(plan)
        require(callback == CALLBACK, "Unexpected callback path")
        # Archived provider status/quiescence receipt is exact owner evidence
        # in the bound inventory. The new source must have no charge reference
        # and every purchase reservation remains paused; no callback is sent.
        value = self._database("new")
        return value["billing_count"] == 0 and value["paused"] is True and value["legacy"] is False

    def new_writers_fenced(self, plan):
        self._bound(plan)
        names = [plan["new_slot"], *(self._name(role) for role in (*DJANGO_ROLES, *GO_ROLES))]
        return all(self._stopped(self._lookup(name)) for name in names) and all(
            not self.go.containers(role) for role in GO_ROLES
        )

    def old_writers_stopped(self):
        return (
            all(self._stopped(self.app.find_exact(i)) for i in self._old_ids())
            and all(not self.app.containers(role) for role in DJANGO_ROLES)
            and self.api_slots() <= {self.plan["new_slot"]}
        )

    def new_background_fenced(self):
        for engine,roles in ((self.app,DJANGO_ROLES),(self.go,("go-worker",))):
            for role in roles:
                if engine.containers(role):
                    return False
                for item in engine.containers(role,running=False):
                    if not self._stopped(engine.find_exact(item["Id"])):
                        return False
        return self._stopped(self._lookup(self._name("go-worker")))

    def api_slots(self):
        names = _docker(["ps", "--format", "{{.Names}}"]).decode().splitlines()
        return {
            name
            for name in names
            if re.fullmatch(
                r"hookstride-prod-private-(?:candidate|fallback|api)-[0-9a-f]{7}",
                name,
            )
        }

    def singleton_writer(self, plan, side):
        self._bound(plan)
        if side == "old":
            old = self.inventory["old_active"]
            return (
                self.api_slots() == {plan["old_slot"]}
                and self.new_writers_fenced(plan)
                and all(self.app.inspect(i)["State"]["Running"] is True for i in old.values())
                and all(self._stopped(self.app.find_exact(i)) for i in self.inventory["old_other"])
                and self.app.inspect(old["api"])["Name"] == "/" + plan["old_slot"]
                and all(
                    {obj["Id"] for obj in self.app.containers(role)} == {old[role]}
                    for role in DJANGO_ROLES
                )
            )
        require(side == "new", "Unknown singleton side")
        if not all(self._stopped(self.app.find_exact(i)) for i in self._old_ids()):
            return False
        if self.api_slots() != {plan["new_slot"]}:
            return False
        obj = self._lookup(plan["new_slot"])
        if (
            obj is None
            or not obj["State"]["Running"]
            or not self._image(obj, plan["images"]["django"])
        ):
            return False
        for role in (*DJANGO_ROLES, *GO_ROLES):
            obj = self._lookup(self._name(role))
            engine = self.app if role in DJANGO_ROLES else self.go
            image = plan["images"]["django" if role in DJANGO_ROLES else "go"]
            if (
                obj is None
                or not obj["State"]["Running"]
                or not self._image(obj, image)
                or {item["Id"] for item in engine.containers(role)} != {obj["Id"]}
            ):
                return False
            if role == "go-worker":
                worker_profile(self.go, obj, plan["candidate_revision"])
                _docker(["exec", obj["Id"], "/hookstride-data-plane", "check-fleet-worker"], 10)
            elif role in GO_ROLES:
                ingress_profile(self.go, role, obj, plan["candidate_revision"])
        return True

    def public_healthy(self, plan, side):
        self._bound(plan)
        host = RuntimeProductionHost() if side == "new" else ProductionHost()
        return host._observe(plan[side + "_slot"]) is True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--journal", required=True)
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--confirm-plan-sha256", required=True)
    parser.add_argument("--approve-restored-backup-sha256")
    parser.add_argument(
        "--phase",
        required=True,
        choices=(
            "fence-old",
            "authorize-reset",
            "assert-reset-authorized",
            "bind-reset-result",
            "stage-new",
            "authorize-new",
            "restore-old-fenced",
            "authorize-old",
            "authorize-old-before-reset",
            "open-new",
            "open-old",
            "refence-new",
        ),
    )
    args = parser.parse_args()
    require(os.geteuid() == 0, "Owner root launch context required")
    plan = validate(read_private_json(args.plan), pending=True)
    require(fingerprint(plan) == args.confirm_plan_sha256, "Exact owner plan approval required")
    inventory = read_private_json(args.inventory)
    journal = Journal(Path(args.journal))
    require(
        all(
            subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 3
            for unit in ("hookstride-api-rollout.timer", "hookstride-api-rollout.service")
        ),
        "Ordinary rollout timer and service must be inactive",
    )
    timer = subprocess.run(["systemctl","is-enabled","hookstride-api-rollout.timer"],
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=False)
    require(timer.stdout.strip() == b"disabled", "Ordinary rollout timer must remain disabled")
    require(
        not any(
            os.path.lexists(Path("/root/.config/hookstride") / name)
            for name in ("pending-managed-rollout", "pending-full-stack-rollout.json")
        ),
        "Ordinary rollout recovery pending",
    )
    with writer_lease(PRODUCTION_ROUTE, PRODUCTION_LOCK) as lease:
        observer=OwnerRouteObserver(plan,inventory)
        require(observer.cluster_matches(), "Actual PostgreSQL cluster/OID drift")
        routes = FreshRoutes(PRODUCTION_ROUTE, lease, plan, journal, observer)
        record = journal.read() if journal.exists() else None
        require(
            record is None or record["plan"] == plan or args.phase == "bind-reset-result",
            "Journal plan identity changed",
        )
        state = record["state"] if record else None
        if args.phase == "fence-old":
            require(state in (None, "prepared", "maintenance"), "Wrong phase to fence old")
            old=routes.observer.app.inspect(inventory["old_active"]["api"])
            require(old["Name"]=="/"+plan["old_slot"] and old["Image"]==plan["old_config"]
                    and old["State"]["Running"] is True,"Old serving image identity drift")
            routes.enter_retryable_maintenance()
        elif args.phase in ("authorize-reset", "assert-reset-authorized"):
            observer = routes.observer
            require(
                routes.current() == "old-fenced"
                and observer.maintenance_identity(plan)
                and observer.maintenance_observed(plan, CALLBACK, "30"),
                "Maintenance fence missing",
            )
            require(
                observer.old_writers_stopped() and observer.new_writers_fenced(plan),
                "Writer fence incomplete",
            )
            require(
                all(plan[key] is None for key in DEFERRED), "Post-reset proof must not be invented"
            )
            if args.phase == "authorize-reset":
                require(state is None, "Existing reset journal; do not repeat reset")
                journal.begin(plan)
                journal.advance(plan, "prepared", "maintenance")
                journal.advance(plan, "maintenance", "old-drained")
                journal.advance(plan, "old-drained", "reset-authorized")
            journal.ensure_durable(plan, "reset-authorized")
        elif args.phase == "bind-reset-result":
            require(
                state == "reset-authorized" and routes.current() == "old-fenced",
                "Reset authority unavailable",
            )
            require(routes.observer.old_writers_stopped(), "Old writers may still run")
            journal.bind_reset_result(record["plan"], plan)
        elif args.phase == "stage-new":
            journal.ensure_durable(plan, "schema-reset")
            require(routes.observer.old_writers_stopped()
                    and routes.observer.new_background_fenced(),"Background writer fence missing")
            routes.switch_new_route_while_fenced()
            journal.advance(plan, "schema-reset", "new-route-fenced")
        elif args.phase == "authorize-new":
            journal.ensure_durable(plan, "new-route-fenced")
            require(
                routes.current() == "new-fenced"
                and routes.observer.old_writers_stopped()
                and routes.observer.new_background_fenced()
                and routes.observer.private_ready(plan, "new")
                and routes.observer.callback_isolated(plan, CALLBACK),
                "New authority preparation refused",
            )
            require(
                routes.observer.maintenance_observed(plan, CALLBACK, "30"),
                "Public route fence missing",
            )
            journal.advance(plan, "new-route-fenced", "committed")
            journal.ensure_durable(plan, "committed")
        elif args.phase == "restore-old-fenced":
            require(
                state
                in (
                    "prepared",
                    "maintenance",
                    "old-drained",
                    "reset-authorized",
                    "schema-reset",
                    "new-route-fenced",
                    "rollback-authorized",
                ),
                "Old route restoration not authorized",
            )
            routes.restore_old_route_while_fenced()
        elif args.phase == "authorize-old-before-reset":
            require(state is None and routes.current() == "old-fenced",
                    "Pre-reset rollback only before any reset journal exists")
            require(all(plan[key] is None for key in DEFERRED),"Expected provisional plan")
            require(routes.observer.new_writers_fenced(plan)
                    and routes.observer.private_ready(plan,"old"),
                    "Exact unchanged old private runtime refused")
            require(routes.observer.maintenance_observed(plan,CALLBACK,"30"),
                    "Old maintenance fence missing")
            journal.begin(plan)
            journal.advance(plan,"prepared","rollback-authorized")
            journal.ensure_durable(plan,"rollback-authorized")
        elif args.phase == "authorize-old":
            require(
                state
                in (
                    "prepared",
                    "maintenance",
                    "old-drained",
                    "reset-authorized",
                    "schema-reset",
                    "new-route-fenced",
                ),
                "Old authority unavailable",
            )
            require(
                args.approve_restored_backup_sha256 == plan["old_backup_sha256"],
                "Exact owner-approved old restore proof required",
            )
            require(
                routes.current() == "old-fenced" and routes.observer.new_writers_fenced(plan),
                "Old restoration fence missing",
            )
            require(routes.observer.old_writers_stopped(), "Old writers may still run")
            journal.advance(plan, state, "rollback-authorized")
            journal.ensure_durable(plan, "rollback-authorized")
        elif args.phase == "open-new":
            try:
                routes.open_new_route()
                if state == "committed":
                    journal.advance(plan, "committed", "opened")
            except Exception:
                if state in ("committed", "opened") and routes.current() in ("new", "new-fenced"):
                    routes.fence_new_writes_for_forward_recovery()
                raise
        elif args.phase == "open-old":
            routes.open_old_route()
            journal.advance(plan, "rollback-authorized", "rolled-back")
        else:
            require(state in ("committed", "opened"), "New forward recovery only after commit")
            routes.fence_new_writes_for_forward_recovery()
        print(json.dumps({"phase": args.phase, "route": routes.current()}, sort_keys=True))


if __name__ == "__main__":
    main()
