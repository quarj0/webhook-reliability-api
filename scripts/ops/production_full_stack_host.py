"""Managed Django full-stack rollout with guarded additive schema expansion.

The root-owned controller, credentials and systemd recovery entrypoint must
be installed and reviewed separately from the application image. This module
never activates Go ownership, reverses migrations, or replaces Redis/PostgreSQL.
"""
import argparse
import base64
import copy
import hashlib
import os
import re
import stat
import subprocess
import sys
import time

import production_go_forward_manifest as go_forward
import production_proxy_attachment as proxy_attachment
from discover_production_candidate import discover_runtime_release, main_revision
from production_application_scope import (
    application_scope,
    build_isolation_candidates,
    isolated_build_paths,
)
from production_deploy_host import ProductionHost, discover_release
from production_deploy_orchestration import (
    HOST_CONTROL,
    NON_RUNTIME,
    _revision_tree,
    changed_paths,
    run_once,
)
from production_deploy_private import (
    MANAGED_LABEL,
    _docker,
    _profile,
    compatible,
    expand_candidate_schema,
    stage_private,
)
from production_deploy_shadow import HOST_HOME, RuntimeShadowHost, _active_revision
from production_forward_manifest import load_host_manifest
from production_full_stack_docker import MANAGED, DockerEngine, verify_peer
from production_full_stack_drain import (
    GO_PROJECT,
    graceful_stop_verified,
    require_cleanly_stopped,
    require_stopped_peer,
)
from production_full_stack_go import (
    DB_BRIDGE,
    EGRESS_BRIDGE,
    GoIngressLifecycle,
    GoRetainedInfrastructure,
    GoWorkerLifecycle,
    ingress_profile,
    private_bridge,
    worker_profile,
)
from production_full_stack_preflight import PROJECT, build_plan, runtime_background_bridge
from production_full_stack_transaction import (
    INGRESS_ROLES,
    ROLES,
    RUNTIME_ROLES,
    Journal,
    apply,
    recover,
    validate,
)
from production_route_transaction import (
    _atomic_route,
    _dirsync,
    _read_route,
    cutover,
    identify,
    identify_runtime,
)
from verify_production_candidate import GitHub

PENDING = HOST_HOME / "pending-full-stack-rollout.json"
ROOT_SCRIPT = "/opt/hookstride-api-rollout/production_full_stack_host.py"
GATEWAY = "database-gateway"
# Exact 4552257 retained-only TCP gateway: current source differs solely by
# accepting/drained state and signal-driven graceful shutdown. Never stop it
# with this profile, never apply the exception to the production Go gateway.
LEGACY_RETAINED_DJANGO_GATEWAY = (
    b"3279925ec4788f6cb8d08ca97ea9139d1e8c998176abe55bbdb6a448967b9847 3.3.5 180006"
)
CURRENT_RETAINED_DJANGO_GATEWAY = (
    b"3c78cc5d37eb86699dfbe4d23df69cf0cd048486a8ff7cfd3cb7533368d20e8a 3.3.5 180006"
)
PUBLISHER_SESSION_PROOF_SQL = (
    "SELECT session_user,current_user,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,"
    "rolreplication,rolinherit FROM pg_roles WHERE rolname=session_user"
)
LEGACY_GATEWAY_TLS_PROBE = (
    "import os,psycopg; from psycopg.conninfo import conninfo_to_dict; "
    "assert os.environ['POSTGRES_CONNECT_HOSTADDR']=='10.240.242.4' "
    "and os.environ['POSTGRES_CONNECT_PORT']=='5432'; "
    "dsn=os.environ['HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL']; "
    "opts=conninfo_to_dict(dsn); "
    "assert opts.get('user')=='hookstride_prod_go_publisher' "
    "and not any(opts.get(key) for key in ('options','service','servicefile','hostaddr')) "
    "and opts.get('sslmode')=='verify-full' "
    "and opts.get('sslrootcert')=='/run/hookstride-db/ca.crt'; "
    "password=os.environ.get('HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD'); "
    "extra={'password':password} if password and not opts.get('password') else {}; "
    "\nwith psycopg.connect(dsn,hostaddr='10.240.242.4',port=5432,"
    "channel_binding='require',connect_timeout=8,autocommit=True,**extra) as connection:\n"
    "    assert connection.pgconn.ssl_in_use; "
    f"assert connection.execute({PUBLISHER_SESSION_PROOF_SQL!r}).fetchone()=="
    "('hookstride_prod_go_publisher','hookstride_prod_go_publisher',"
    "False,False,False,False,False,False)"
)
SIGNATURE = (
    "import hashlib,psycopg; from pathlib import Path; "
    "p=Path('deploy/egress/database_gateway.py'); "
    "print(hashlib.sha256(p.read_bytes()).hexdigest(),psycopg.__version__,psycopg.pq.version())"
)
ROUTE_PROBE = (
    "from pathlib import Path; from deploy.egress.start_worker import routed_interfaces; "
    "raise SystemExit(bool(routed_interfaces(Path('/proc/net/route').read_text(),"
    "Path('/proc/net/ipv6_route').read_text())))"
)
WORKER_PROBE = (
    "import os,socket; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); "
    "import django; django.setup(); from django.db import connection; "
    "from config.celery import app; node='celery@'+socket.gethostname(); "
    "connection.ensure_connection(); "
    "assert connection.connection.pgconn.ssl_in_use; "
    "assert app.control.ping(destination=[node],timeout=5)==[{node:{'ok':'pong'}}]; "
    "queues=app.control.inspect(destination=[node],timeout=5).active_queues(); "
    "assert queues and queues.get(node)"
)
RECOVERY_PROBE = (
    "import os,sys; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); "
    "import django; django.setup(); from django.core.cache import caches; "
    "from django.utils.dateparse import parse_datetime; "
    "from apps.webhooks.delivery_recovery import RECOVERY_HEARTBEAT; "
    "value=caches['delivery_recovery'].get(RECOVERY_HEARTBEAT); "
    "assert value and parse_datetime(value)>=parse_datetime(sys.argv[1])"
)
BEAT_PROBE = (
    "from pathlib import Path; "
    "raise SystemExit(not any(Path('/tmp').glob('webhook-celerybeat-schedule*')))"
)
HOST_FILES = frozenset({
    "scripts/ops/production_application_scope.py",
    "scripts/ops/test_production_application_scope.py",
    "scripts/ops/production_full_stack_host.py",
    "scripts/ops/production_forward_manifest.py",
    "scripts/ops/production_go_forward_manifest.py",
    "scripts/ops/production_proxy_attachment.py",
    "scripts/ops/test_production_proxy_attachment.py",
    "scripts/ops/test_production_go_forward_manifest.py",
    "scripts/ops/test_production_forward_manifest.py",
    "scripts/ops/production_full_stack_docker.py",
    "scripts/ops/production_full_stack_go.py",
    "scripts/ops/production_full_stack_preflight.py",
    "scripts/ops/production_full_stack_transaction.py",
    "scripts/ops/production_full_stack_drain.py",
    "scripts/ops/test_production_full_stack_host.py",
    "scripts/ops/test_production_full_stack_docker.py",
    "scripts/ops/test_production_full_stack_go.py",
    "scripts/ops/test_production_full_stack_preflight.py",
    "scripts/ops/test_production_full_stack_transaction.py",
    "scripts/ops/test_production_full_stack_drain.py",
})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def retained_django_gateway_compatible(gateway, application, *, legacy_peer=None):
    """Strict by default; one exact historical retained-only profile."""
    if gateway == application:
        return True
    return (
        gateway.strip() == LEGACY_RETAINED_DJANGO_GATEWAY
        and application.strip() == CURRENT_RETAINED_DJANGO_GATEWAY
        and legacy_peer is not None
        and legacy_peer.strip() == CURRENT_RETAINED_DJANGO_GATEWAY
    )


# Offline archive comparison is used only by separately invoked recovery
# tooling and disposable CI. The runtime controller never executes it.
OFFLINE_REVIEW_FILES = frozenset({"scripts/ops/database_migration_check.py"})


MIGRATION_PATH = re.compile(r"apps/([A-Za-z0-9_]+)/migrations/([0-9][A-Za-z0-9_]*)\.py")
# Exact empty package marker for the newly reviewed security migration graph.
# A marker alone is not a schema expansion and never becomes a manifest node.
SECURITY_MIGRATION_MARKER = "apps/security/migrations/__init__.py"
DESTINATIONS_MIGRATION_MARKER = "apps/destinations/migrations/__init__.py"
EMPTY_GIT_BLOB = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def supported_paths(paths, *, allow_expansion=False):
    """Allow guarded expansions, but not infrastructure or ownership changes."""
    for path in paths:
        if allow_expansion and (
            MIGRATION_PATH.fullmatch(path)
            or path in {SECURITY_MIGRATION_MARKER, DESTINATIONS_MIGRATION_MARKER}
        ):
            continue
        if (path in HOST_CONTROL or path in HOST_FILES or path in NON_RUNTIME
                or path in OFFLINE_REVIEW_FILES):
            continue
        if path.startswith(("frontend/", ".github/", "scripts/ci/", "tests/", "docs/")):
            continue
        if path in ("pyproject.toml", "uv.lock"):
            continue
        forbidden = ("authority", "handoff", "cutover", "go_managed")
        if path.startswith(("apps/", "config/")) and not (
            "/migrations/" in path or path.startswith("config/settings")
            or any(part in path.lower() for part in forbidden)
        ):
            continue
        return False
    return bool(paths)


def new_migration_files(github, before, after, paths):
    """Reject changes to historical migrations, including renames and deletions."""
    migrations = {path for path in paths if "/migrations/" in path}
    if not migrations:
        return set()
    old_tree = _revision_tree(github, before)
    new_tree = _revision_tree(github, after)
    result = set()
    if SECURITY_MIGRATION_MARKER in migrations:
        require(SECURITY_MIGRATION_MARKER not in old_tree
                and new_tree.get(SECURITY_MIGRATION_MARKER) == ("blob", "100644", EMPTY_GIT_BLOB)
                and "apps/security/migrations/0001_workspace_saml_configuration.py" in migrations,
                "Only the exact new empty security migration package is eligible")
        migrations.remove(SECURITY_MIGRATION_MARKER)
    if DESTINATIONS_MIGRATION_MARKER in migrations:
        require(DESTINATIONS_MIGRATION_MARKER not in old_tree
                and new_tree.get(DESTINATIONS_MIGRATION_MARKER)
                == ("blob", "100644", EMPTY_GIT_BLOB)
                and "apps/destinations/migrations/0001_project_replay_runtime.py" in migrations,
                "Only the exact new empty destinations migration package is eligible")
        migrations.remove(DESTINATIONS_MIGRATION_MARKER)
    for path in migrations:
        match = MIGRATION_PATH.fullmatch(path)
        entry = new_tree.get(path)
        require(match and path not in old_tree and entry and entry[:2] == ("blob", "100644"),
                "Only new regular migration files are eligible for automatic expansion")
        result.add(match.groups())
    return result


def _private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077 and path.resolve() == path.absolute(),
            "Untrusted full-stack state directory")
    _dirsync(path.parent)
    return path


def _candidate_record(plan):
    return {key: plan[key] for key in ("revision", "image", "run_id", "run_attempt")}


def _old_active(plan):
    return {"slot": plan["old_slot"], "revision": plan["old_revision"]}


def _exact_service(role):
    output = _docker(["ps", "-q", "--no-trunc", "--filter",
                      "label=com.docker.compose.project=" + PROJECT, "--filter",
                      "label=com.docker.compose.service=" + role])
    ids = output.decode().splitlines()
    require(len(ids) == 1 and re.fullmatch(r"[a-f0-9]{64}", ids[0]),
            "Expected exactly one running production service")
    return ids[0]


def _retry(check, timeout=60):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                return True
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(2)


class FullStackHost:
    def __init__(self, host, revision):
        require(re.fullmatch(r"[a-f0-9]{40}", revision), "Exact revision required")
        self.host = host
        self.revision = revision
        self.route_journal = HOST_HOME / ("full-stack-route-" + revision)
        signal_dir = HOST_HOME / ("full-stack-signals-" + revision)
        self.engine = DockerEngine(PROJECT, signal_dir=_private_dir(signal_dir))

    def lock(self):
        return self.host.lock()

    def require_recovery_fence(self):
        proc = subprocess.run(
            ["/usr/bin/systemctl", "show", "hookstride-api-rollout.service",
             "-p", "ExecStart", "-p", "ExecStopPost"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=False,
        )
        lines = proc.stdout.decode().splitlines()
        return proc.returncode == 0 and all(
            any(line.startswith(key + "=") and ROOT_SCRIPT + " " + flag in line
                for line in lines)
            for key, flag in (("ExecStart", "--apply"), ("ExecStopPost", "--recover"))
        )

    def _fresh(self, plan):
        found = discover_release(self.host.github, plan["old_revision"])
        return found == {"status": "verified", **_candidate_record(plan)}

    def _gateway(self, plan):
        gateway = self.engine.inspect(plan["gateway"])
        return (
            _exact_service(GATEWAY) == plan["gateway"]
            and gateway["State"].get("Health", {}).get("Status") == "healthy"
            and _docker(["exec", plan["gateway"], "python", "-B", "-c", SIGNATURE])
            == _docker(["exec", plan["new_slot"], "python", "-B", "-c", SIGNATURE])
        )

    def _pairs(self, plan):
        image = self.engine.image(plan["image"])
        require(plan["image"] in image["RepoDigests"]
                and image["Config"]["Labels"]["org.opencontainers.image.revision"] == self.revision,
                "Candidate image identity changed")
        api = self.engine.inspect(plan["new_slot"])
        require(api["Image"] == image["Id"] and api["Config"]["Labels"].get(
            "org.opencontainers.image.revision") == self.revision,
            "Private API identity changed")
        for role in ROLES:
            old, new = (self.engine.inspect(plan[side][role]) for side in ("old", "new"))
            require(old["Id"] == plan["old"][role] and new["Id"] == plan["new"][role],
                    "Service identity changed")
            require(all(obj["Config"]["Labels"].get("com.docker.compose.project") == PROJECT
                        and obj["Config"]["Labels"].get("com.docker.compose.service") == role
                        for obj in (old, new)), "Service labels changed")
            self._verify_background_peer(plan, old, new, image["Id"])
            allowed = {old["Id"], new["Id"]}
            require(all(item["Id"] in allowed for item in self.engine.containers(role)),
                    "Unexpected third consumer")

    def _verify_background_peer(self, plan, old, new, image_id):
        verify_peer(old, new, image_id, self.revision)

    def _preflight(self, candidate, slot, *, private_network=None, old_revision=None):
        services = {role: self.engine.inspect(_exact_service(role))
                    for role in (*ROLES, GATEWAY)}
        names = {name for obj in services.values()
                 for name in obj["NetworkSettings"]["Networks"]}
        if private_network is not None:
            names.add(private_network)
        networks = {name: self.engine.network(name) for name in names}
        api = self.engine.inspect(slot)
        image = self.engine.image(candidate["image"])
        build_plan(candidate, api, image, services, networks,
                   private_network=private_network, old_revision=old_revision)
        worker = services["worker"]
        endpoint = worker["NetworkSettings"]["Networks"][PROJECT + "_egress"]
        require((endpoint.get("IPAMConfig") or {}).get("IPv4Address") == "10.240.242.2",
                "Worker fixed address not explicitly configured")
        _docker(["exec", worker["Id"], "python", "-B", "-c", ROUTE_PROBE])
        gateway_signature = _docker([
            "exec", services[GATEWAY]["Id"], "python", "-B", "-c", SIGNATURE,
        ])
        candidate_signature = _docker(["exec", slot, "python", "-B", "-c", SIGNATURE])
        legacy_peer = None
        if gateway_signature != candidate_signature and private_network is not None:
            active = self.host.active()
            require(active["revision"] == old_revision,
                    "Retained gateway active generation changed")
            legacy_peer = _docker(["exec", active["slot"], "python", "-B", "-c", SIGNATURE])
        require(retained_django_gateway_compatible(gateway_signature, candidate_signature,
                                                   legacy_peer=legacy_peer),
                "Gateway compatibility requires separate review")
        if legacy_peer is not None:
            # Exact live restricted publisher route; no application rows,
            # credentials or provider operations are touched or printed.
            _docker(["exec", worker["Id"], "python", "-B", "-c", LEGACY_GATEWAY_TLS_PROBE], 20)
        return services, image

    def prepare(self, active, candidate, *, migrations=None):
        """Prepare stopped peers under the existing writer lock."""
        require(self.require_recovery_fence(), "Install and verify the recovery unit first")
        require(not os.path.lexists(PENDING) and not os.path.lexists(self.route_journal),
                "Existing full-stack journal or receipt requires review")
        require(not any(HOST_HOME.glob("full-stack-" + self.revision + "-*.json")),
                "This release already has a terminal receipt")
        slot = "hookstride-prod-private-candidate-" + self.revision[:7]
        if migrations:
            def before_ready():
                def fresh():
                    return (
                        self.host.active() == active
                        and self.host.public_healthy(active["slot"])
                        and discover_release(self.host.github, active["revision"])
                        == {"status": "verified", **candidate}
                    )
                expand_candidate_schema(active, candidate, slot, fresh=fresh,
                                        allowed_migrations=migrations)
            self.host.stage_private(active, candidate, slot, before_ready=before_ready)
        else:
            self.host.stage_private(active, candidate, slot)
        require(self.host.compatible(active, candidate, slot), "Schema parity failed")
        services, image = self._preflight(candidate, slot)
        old = {role: services[role]["Id"] for role in ROLES}
        new = {role: self.engine.create_peer(role, services[role], candidate["image"],
                                             image["Id"], self.revision)
               for role in ROLES}
        return {**candidate, "old_revision": active["revision"], "old_slot": active["slot"],
                "new_slot": slot, "old": old, "new": new, "gateway": services[GATEWAY]["Id"]}

    def validate_prepared(self, plan):
        if not self._fresh(plan) or self.host.active() != _old_active(plan):
            return False
        candidate = _candidate_record(plan)
        if not self.host.compatible(_old_active(plan), candidate, plan["new_slot"]):
            return False
        services, _ = self._preflight(candidate, plan["new_slot"])
        self._pairs(plan)
        return (
            all(services[role]["Id"] == plan["old"][role] for role in ROLES)
            and services[GATEWAY]["Id"] == plan["gateway"]
            and all(self.engine.inspect(plan["new"][role])["State"]["Status"] == "created"
                    for role in ROLES)
            and self.host.public_healthy(plan["old_slot"])
        )

    def validate_recovery(self, plan):
        self._pairs(plan)
        route, _ = _read_route(self.host.route)
        require(identify(route) in (plan["old_slot"], plan["new_slot"]),
                "Unknown managed route during recovery")
        require(_exact_service(GATEWAY) == plan["gateway"], "Gateway identity changed")

    def ensure_stopped(self, role, identity):
        self.engine.stop(role, identity)

    def _background_bridge(self, role, obj):
        return set()

    def _healthy(self, role, identity):
        obj = self.engine.inspect(identity)
        if (obj["State"]["Running"] is not True or _exact_service(role) != identity
                or not self.engine.term_ready(identity)):
            return False
        extra = self._background_bridge(role, obj)
        if role == "worker":
            networks = obj["NetworkSettings"]["Networks"]
            expected = {PROJECT + "_backend", PROJECT + "_egress"} | extra
            if (set(networks) != expected or networks[PROJECT + "_egress"]["IPAddress"]
                    != "10.240.242.2" or not all(
                        self.engine.network(name)["Internal"] is True for name in expected)):
                return False
            _docker(["exec", identity, "python", "-B", "-c", ROUTE_PROBE])
            _docker(["exec", identity, "python", "-B", "-c", WORKER_PROBE], 25)
        elif role == "delivery-recovery":
            _docker(["exec", identity, "python", "-B", "-c", RECOVERY_PROBE,
                     obj["State"]["StartedAt"]], 15)
        elif role == "beat":
            _docker(["exec", identity, "python", "-B", "-c", BEAT_PROBE], 15)
        else:
            return False
        return True

    def ensure_running(self, role, identity, peer):
        self.engine.start(role, identity, peer)
        require(_retry(lambda: self._healthy(role, identity), 75),
                "Service failed identity-specific readiness")
        self.engine.set_restart_policy(identity, "unless-stopped")

    def _services_healthy(self, plan, side):
        return all(self._healthy(role, plan[side][role]) for role in ROLES)

    def verify_new_services(self, plan):
        return self._gateway(plan) and self._services_healthy(plan, "new")

    def switch_route(self, plan):
        def verify():
            require(self._fresh(plan) and main_revision(self.host.github) == self.revision,
                    "Release changed before route switch")
            require(self.verify_new_services(plan), "New service health changed")
        cutover(self.host.route, self.route_journal, plan["old_slot"], plan["new_slot"],
                self.host._observe, lease=self.host.lease, before_switch=verify)

    def restore_route(self, plan):
        current, _ = _read_route(self.host.route)
        if not os.path.lexists(self.route_journal):
            require(identify(current) == plan["old_slot"], "Unknown route before rollback")
        else:
            before, _ = _read_route(self.route_journal / "before.json")
            after, _ = _read_route(self.route_journal / "candidate.json")
            require(identify(before) == plan["old_slot"] and identify(after) == plan["new_slot"]
                    and current in (before, after), "Unknown route journal state")
            if current == after:
                _atomic_route(self.host.route, after, before, self.host.lease)
        require(self.host._observe(plan["old_slot"]), "Old API route restoration unverified")

    def verify_release(self, plan):
        return (self.host.active()["slot"] == plan["new_slot"]
                and self.host.public_healthy(plan["new_slot"])
                and self.verify_new_services(plan))

    def verify_restored(self, plan):
        return (self.host.active() == _old_active(plan)
                and self.host.public_healthy(plan["old_slot"])
                and self._services_healthy(plan, "old"))


class RuntimeFullStackHost(FullStackHost):
    """Bind the runtime-v2 journal to exact Go and Django lifecycle adapters.

    The caller must supply a commissioned dual-runtime host and a prepared
    version-2 plan. No initial ownership transfer or implicit commissioning
    is performed. Only a commissioned dual-runtime route selects this adapter.
    """

    supports_runtime_v2 = True

    def __init__(self, host, plan, *, private_network, database_network):
        validate(plan)
        require(plan.get("schema_version") == 2, "Runtime-v2 journal required")
        super().__init__(host, plan["revision"])
        self.plan = copy.deepcopy(plan)
        self.private_network = private_network
        signal_dir = HOST_HOME / ("full-stack-go-signals-" + self.revision)
        go = DockerEngine(GO_PROJECT, signal_dir=_private_dir(signal_dir))
        self.ingress = GoIngressLifecycle(go, _docker, host._observe)
        self.worker = GoWorkerLifecycle(go, _docker)
        self.retained = GoRetainedInfrastructure(go, _docker, database_network)

    def _bound(self, plan):
        require(plan == self.plan, "Runtime transaction plan changed")

    def _fresh(self, plan):
        self._bound(plan)
        return discover_runtime_release(self.host.github, plan["old_revision"]) == {
            "status": "verified", **_candidate_record(plan), "images": plan["images"],
        }

    def _api_identity(self, plan, side):
        self._bound(plan)
        require(side in ("old", "new") and "api_ids" in plan, "Unbound private API")
        identity = plan["api_ids"][side]
        revision = plan["old_revision"] if side == "old" else plan["revision"]
        obj = self.engine.inspect(identity)
        require(obj["Id"] == identity and obj["Name"] == "/" + plan[side + "_slot"]
                and obj["Config"]["Labels"].get("org.opencontainers.image.revision") == revision
                and obj["State"].get("Restarting") is False
                and obj["State"].get("Dead") is False,
                "Private Django API identity changed")
        _profile(obj, private_network=self.private_network)
        return obj

    def _verify_api_pair(self, plan):
        if "api_ids" in plan:
            for side in ("old", "new"):
                self._api_identity(plan, side)

    def _pairs(self, plan):
        super()._pairs(plan)
        self._verify_api_pair(plan)

    def _retire_api(self, plan, inactive, active):
        # Older runtime-v2 receipts did not bind API IDs. Never stop an
        # unbound container based on its reusable slot name alone.
        if "api_ids" not in plan:
            return
        require(inactive != active and {inactive, active} == {"old", "new"},
                "Invalid API retirement sides")
        self._verify_api_pair(plan)
        serving = self._api_identity(plan, active)
        require(serving["State"]["Running"] is True
                and self.host._observe(plan[active + "_slot"]) is True,
                "Cannot retire Django API without verified serving route")
        identity = plan["api_ids"][inactive]
        marker = self.engine.signal_dir / identity
        if (self._api_identity(plan, inactive)["State"]["Running"] is True
                and not os.path.lexists(marker)):
            require(_retry(lambda: self.engine.term_ready(identity), 30),
                    "Django API graceful shutdown handler unavailable")
        # Reobserve immediately before fencing the old API. The writer lease
        # is held by the journal coordinator for the entire operation.
        require(self.host._observe(plan[active + "_slot"]) is True,
                "Serving route changed before Django API retirement")
        graceful_stop_verified(
            self.engine, identity, lambda: self._api_identity(plan, inactive),
        )
        require_cleanly_stopped(self._api_identity(plan, inactive))
        require(self.host._observe(plan[active + "_slot"]) is True,
                "Serving route changed after Django API retirement")

    def _verify_background_peer(self, plan, old, new, image_id):
        self._bound(plan)
        verify_peer(old, new, image_id, self.revision, previous_revision=plan["old_revision"])
        for obj in (old, new):
            self._background_bridge(obj["Config"]["Labels"]["com.docker.compose.service"], obj)

    def _background_bridge(self, role, obj):
        require(role in ROLES, "Unknown Django background role")
        identity = obj["Id"]
        require(identity in (self.plan["old"][role], self.plan["new"][role]),
                "Unknown Django background generation")
        revision = (self.plan["old_revision"] if identity == self.plan["old"][role]
                    else self.plan["revision"])
        return runtime_background_bridge(
            role, obj, self.private_network, revision, self.engine.network(self.private_network),
        )

    def _retained_live_api_slots(self, plan):
        # Before journal creation both APIs must run. During terminal recovery
        # only the exact journal-authorized serving API may be running.
        self._bound(plan)
        running = {side: plan[side + "_slot"] for side in ("old", "new")
                   if self._api_identity(plan, side)["State"]["Running"] is True}
        if set(running) == {"old", "new"}:
            return running
        require(len(running) == 1, "Retained gateway requires a serving API")
        side = next(iter(running))
        active_revision = plan["old_revision"] if side == "old" else plan["revision"]
        require(self.host.active() == {"slot": running[side], "revision": active_revision},
                "Retained gateway serving API changed")
        states = {"pending", "rolled-back"} if side == "old" else {"committed"}
        paths = [PENDING, *(HOST_HOME / ("full-stack-" + plan["revision"] + "-" + state + ".json")
                            for state in ("committed", "rolled-back"))]
        records = [Journal(path).read() for path in paths if os.path.lexists(path)]
        require(len(records) == 1 and records[0]["plan"] == plan
                and records[0]["state"] in states, "Retained gateway journal authority changed")
        return running

    def verify_retained(self, plan):
        self._bound(plan)
        if "api_ids" not in plan:
            # Historical unbound journals keep strict original behavior.
            return self._gateway(plan) and self.retained.verify_retained(plan)
        running = self._retained_live_api_slots(plan)
        gateway = self.engine.inspect(plan["gateway"])
        if (_exact_service(GATEWAY) != plan["gateway"]
                or gateway["State"].get("Health", {}).get("Status") != "healthy"):
            return False
        gateway_signature = _docker(["exec", plan["gateway"], "python", "-B", "-c", SIGNATURE])
        signatures = {side: _docker(["exec", slot, "python", "-B", "-c", SIGNATURE])
                      for side, slot in running.items()}
        # Preflight required both exact current application signatures before
        # journaling the legacy exception. A retired API cannot be exec'd;
        # an exact terminal journal and serving API remain mandatory.
        current_side = "new" if "new" in signatures else "old"
        application = signatures[current_side]
        other_side = "old" if current_side == "new" else "new"
        legacy_peer = signatures.get(other_side, application)
        if not retained_django_gateway_compatible(gateway_signature, application,
                                                   legacy_peer=legacy_peer):
            return False
        # The Go gateway keeps exact strict signature equality, using the
        # bound live API after rollback rather than executing a stopped peer.
        return self.retained.verify_retained({**plan, "new_slot": running[current_side]})

    def verify_previous_ingress(self, plan):
        self._bound(plan)
        return self.ingress.verify_previous_ingress(plan)

    def verify_candidate_ingress(self, plan):
        self._bound(plan)
        return self.ingress.verify_candidate_ingress(plan)

    def start_candidate_ingress(self, plan):
        self._bound(plan)
        self.ingress.start_candidate_ingress(plan)

    def discard_candidate_ingress(self, plan):
        self._bound(plan)
        self._retire_api(plan, "new", "old")
        self.ingress.discard_candidate_ingress(plan)

    def retire_previous_ingress(self, plan):
        self._bound(plan)
        self._retire_api(plan, "old", "new")
        self.ingress.retire_previous_ingress(plan)

    def verify_ingress_retired(self, plan):
        self._bound(plan)
        if "api_ids" in plan:
            require_cleanly_stopped(self._api_identity(plan, "old"))
        return self.ingress.verify_ingress_retired(plan)

    def ensure_stopped(self, role, identity):
        require(role in RUNTIME_ROLES and identity in {
            self.plan["old"][role], self.plan["new"][role],
        }, "Unknown runtime service identity")
        if role == "go-worker":
            self.worker.ensure_stopped(self.plan, identity)
        else:
            require(role in ROLES, "Ingress retirement requires route verification")
            super().ensure_stopped(role, identity)

    def ensure_running(self, role, identity, peer):
        require(role in RUNTIME_ROLES and (identity, peer) in (
            (self.plan["old"][role], self.plan["new"][role]),
            (self.plan["new"][role], self.plan["old"][role]),
        ), "Unknown runtime generation pair")
        if role == "go-worker":
            self.worker.ensure_running(self.plan, identity, peer)
        else:
            require(role in ROLES, "Ingress staging requires parallel readiness")
            super().ensure_running(role, identity, peer)

    def validate_prepared(self, plan):
        self._bound(plan)
        if not self._fresh(plan) or self.host.active() != _old_active(plan):
            return False
        if not compatible(_old_active(plan), _candidate_record(plan), plan["new_slot"],
                          private_network=self.private_network):
            return False
        services, _ = self._preflight(
            _candidate_record(plan), plan["new_slot"], private_network=self.private_network,
            old_revision=plan["old_revision"],
        )
        self._pairs(plan)
        return (
            all(services[role]["Id"] == plan["old"][role] for role in ROLES)
            and services[GATEWAY]["Id"] == plan["gateway"]
            and self.verify_retained(plan)
            and self.verify_previous_ingress(plan)
            and self.worker.verify_worker(plan, "old")
            and self._services_healthy(plan, "old")
            and all(self.engine.inspect(plan["new"][role])["State"]["Status"] == "created"
                    for role in ROLES)
            and self.host.public_healthy(plan["old_slot"])
        )

    def validate_recovery(self, plan):
        self._bound(plan)
        self._pairs(plan)
        route, _ = _read_route(self.host.route)
        require(identify_runtime(route) in (plan["old_slot"], plan["new_slot"]),
                "Unknown runtime route during recovery")
        require(self.verify_retained(plan), "Retained infrastructure changed")

    def verify_new_services(self, plan):
        self._bound(plan)
        self._verify_api_pair(plan)
        return (self.verify_retained(plan) and self._services_healthy(plan, "new")
                and self.worker.verify_worker(plan, "new"))

    def switch_route(self, plan):
        self._bound(plan)

        def verify():
            require(self._fresh(plan) and main_revision(self.host.github) == self.revision,
                    "Runtime release changed before route switch")
            require(self.verify_new_services(plan) and self.verify_candidate_ingress(plan),
                    "Runtime readiness changed before route switch")

        cutover(self.host.route, self.route_journal, plan["old_slot"], plan["new_slot"],
                self.host._observe, lease=self.host.lease, before_switch=verify, runtime=True)

    def restore_route(self, plan):
        self._bound(plan)
        current, _ = _read_route(self.host.route)
        if not os.path.lexists(self.route_journal):
            require(identify_runtime(current) == plan["old_slot"], "Unknown runtime route")
        else:
            before, _ = _read_route(self.route_journal / "before.json")
            after, _ = _read_route(self.route_journal / "candidate.json")
            require(identify_runtime(before) == plan["old_slot"]
                    and identify_runtime(after) == plan["new_slot"]
                    and current in (before, after), "Unknown runtime route journal state")
            if current == after:
                _atomic_route(self.host.route, after, before, self.host.lease)
        require(self.host._observe(plan["old_slot"]), "Previous runtime route unverified")

    def verify_release(self, plan):
        self._bound(plan)
        return (self.host.active() == {"slot": plan["new_slot"], "revision": plan["revision"]}
                and self.host.public_healthy(plan["new_slot"])
                and self.verify_candidate_ingress(plan) and self.verify_new_services(plan))

    def verify_restored(self, plan):
        self._bound(plan)
        self._verify_api_pair(plan)
        return (self.host.active() == _old_active(plan)
                and self.host.public_healthy(plan["old_slot"])
                and self.verify_retained(plan) and self.verify_previous_ingress(plan)
                and self.worker.verify_worker(plan, "old") and self._services_healthy(plan, "old"))


class RuntimeProductionHost(ProductionHost):
    """Use the existing lock and exact dual-runtime origin/edge observations."""

    active = RuntimeShadowHost.active
    public_healthy = RuntimeShadowHost.public_healthy

    def _observe(self, slot):
        consecutive = 0

        def check():
            nonlocal consecutive
            try:
                healthy = self.active()["slot"] == slot and self.public_healthy(slot)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                healthy = False
            consecutive = consecutive + 1 if healthy else 0
            return consecutive >= 2

        return _retry(check, 65)


def current_host(github=None):
    host = ProductionHost(github)
    route, _ = _read_route(host.route)
    try:
        identify_runtime(route)
    except ValueError:
        identify(route)  # Never adopt an unknown route as a legacy deployment.
        return host
    return RuntimeProductionHost(github)


def _exact_go_service(engine, role):
    ids = _docker([
        "ps", "-q", "--no-trunc", "--filter", "label=com.docker.compose.project=" + GO_PROJECT,
        "--filter", "label=com.docker.compose.service=" + role,
    ]).decode().splitlines()
    require(len(ids) == 1 and re.fullmatch(r"[a-f0-9]{64}", ids[0]),
            "Expected exactly one running Go service")
    obj = engine.inspect(ids[0])
    labels = obj["Config"]["Labels"]
    require(obj["Id"] == ids[0] and obj["State"]["Running"] is True
            and labels.get("com.docker.compose.project") == GO_PROJECT
            and labels.get("com.docker.compose.service") == role,
            "Go service identity changed")
    return obj


def runtime_networks(engine, old_api, gateway, revision):
    private = ingress_profile(engine, "go-api", old_api, revision)
    endpoints = set(gateway["NetworkSettings"]["Networks"])
    require(DB_BRIDGE in endpoints and len(endpoints) == 2,
            "Unexpected Go gateway network membership")
    database = (endpoints - {DB_BRIDGE}).pop()
    require(database != private, "Gateway and private ingress bridges overlap")
    private_bridge(engine, database)
    return private, database


# Only the separately reviewed first activation of bounded Testing simulation
# cleanup can change settings through the ordinary runtime path. This does
# not grant settings authority generally or allow a different task/interval.
SETTINGS_PATH = "config/settings.py"
TESTING_SCHEDULE_OLD = (
    "blob", "100644", "074d7962390a58353df0deb346be7b01ce537b92",
)
TESTING_SCHEDULE_NEW = (
    "blob", "100644", "070801e338a9ab59b66eb1cb5d1e89b3791384e4",
)
TESTING_SCHEDULE_ANCHOR = b"CELERY_BEAT_SCHEDULE = {\n"
TESTING_SCHEDULE_ADDITION = (
    b'    "prune-testing-simulations": {\n'
    b'        "task": "apps.ingress.tasks.prune_testing_simulations",\n'
    b'        "schedule": 60.0,\n'
    b'        "options": {"expires": 55},\n'
    b'    },\n'
)
TESTING_SCHEDULE_TASKS = {
    "apps/ingress/tasks.py": (
        "blob", "100644", "a62cf005619b4e2d56c47195bb6cad93fbb456b8",
    ),
    "apps/ingress/testing_retention.py": (
        "blob", "100644", "1e46f3db76b826dcce6ad80d89547c2c877dc388",
    ),
}


def _settings_schedule_delta(old, new):
    return (
        old.count(TESTING_SCHEDULE_ANCHOR) == 1
        and TESTING_SCHEDULE_ADDITION not in old
        and old.replace(
            TESTING_SCHEDULE_ANCHOR,
            TESTING_SCHEDULE_ANCHOR + TESTING_SCHEDULE_ADDITION,
            1,
        ) == new
    )


def _verified_settings_bytes(github, entry, digest):
    blob = github.metadata("/git/blobs/" + entry[2])
    require(blob.get("sha") == entry[2] and blob.get("encoding") == "base64"
            and type(blob.get("size")) is int and 0 < blob["size"] <= 65536
            and isinstance(blob.get("content"), str) and len(blob["content"]) <= 100000,
            "Reviewed settings source is not bounded immutable text")
    raw = base64.b64decode("".join(blob["content"].split()), validate=True)
    require(len(raw) == blob["size"] and hashlib.sha256(raw).hexdigest() == digest,
            "Reviewed settings source digest differs")
    return raw


def reviewed_testing_schedule(github, before, after, paths):
    if SETTINGS_PATH not in paths:
        return False
    # The migration expansion is separately authorized and deployed first.
    require(not any("/migrations/" in path for path in paths),
            "Testing schedule requires previously commissioned schema")
    old_tree = _revision_tree(github, before)
    new_tree = _revision_tree(github, after)
    require(old_tree.get(SETTINGS_PATH) == TESTING_SCHEDULE_OLD
            and new_tree.get(SETTINGS_PATH) == TESTING_SCHEDULE_NEW
            and all(new_tree.get(path) == entry for path, entry in TESTING_SCHEDULE_TASKS.items()),
            "Unsupported reviewed Testing settings or task identity")
    old = _verified_settings_bytes(
        github, TESTING_SCHEDULE_OLD,
        "6bbc6197a68ac5d5b5a1b71f16998da00a1241f53197f8f2bd4d08a4e3aa4dcf",
    )
    new = _verified_settings_bytes(
        github, TESTING_SCHEDULE_NEW,
        "ec01081caa60d18ede05e9554f065edb3ef478b13ae646a001061743dfde7dfa",
    )
    require(_settings_schedule_delta(old, new),
            "Only the reviewed minute Testing cleanup schedule is eligible")
    return True


# These newly added files are reviewed offline observation tooling, not
# runtime schema authority. Pin both the path and Git blob; never execute
# these SQL files or the renderer as part of a rollout.
OFFLINE_OBSERVATION_BLOBS = {
    "dataplane/dashboard_observability_v3_draft.sql": "92d6831205f1017b1427a15e9b66110b9296596a",
    "dataplane/dashboard_revision_counters_draft.sql": "92747b7cb358f28eaf0ca5761755e8c28c3e9182",
    "dataplane/render_observation_contract.py": "d39af601be1c5415d1a114e15da4bea2a8616601",
}


# The independent monitor is deployed separately. Accept only this exact
# reviewed dependency-only transition, never arbitrary ops or package changes.
INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION = {
    "ops/reliability/cloudflare/package.json": (
        "58ce83a63125fabbbe1275402a610550c610b871",
        "dd1b18cc8c95f7ed3526b46a2f44d86d86b6185e",
    ),
    "ops/reliability/cloudflare/package-lock.json": (
        "b5c35191d8f2a1fd1c550dbc7fc2723eec237411",
        "a94cf2eb47d2d3ffa554cd652436f0a675e50a49",
    ),
}


def without_reviewed_nonruntime_artifacts(github, before, after, paths):
    """Exclude only pinned offline additions and the exact monitor lock pair."""
    paths = set(paths)
    reviewed = paths.intersection(OFFLINE_OBSERVATION_BLOBS)
    monitor = paths.intersection(INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION)
    if not reviewed and not monitor:
        return paths
    old_tree = _revision_tree(github, before)
    new_tree = _revision_tree(github, after)
    excluded = {
        path for path in reviewed
        if path not in old_tree
        and new_tree.get(path) == ("blob", "100644", OFFLINE_OBSERVATION_BLOBS[path])
    }
    # Both files must move together, with exact old and new regular-blob IDs.
    if monitor == set(INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION) and all(
        old_tree.get(path) == ("blob", "100644", old_sha)
        and new_tree.get(path) == ("blob", "100644", new_sha)
        for path, (old_sha, new_sha) in INDEPENDENT_MONITOR_DEPENDENCY_TRANSITION.items()
    ):
        excluded.update(monitor)
    return paths - excluded


def supported_runtime_paths(paths, *, go_manifest=None, testing_schedule=False):
    # Application Go code is eligible; schema, infrastructure, and ownership
    # protocol changes must still receive dedicated compatibility review.
    requested = go_forward.forward_paths(paths)
    if go_manifest is not None:
        try:
            go_forward.validate(go_manifest)
        except ValueError:
            return False
        if requested != {entry["path"] for entry in go_manifest["files"]}:
            return False
    remaining = set()
    for path in paths:
        if path == SETTINGS_PATH and testing_schedule:
            continue
        if path in requested and go_manifest is not None:
            continue
        if path.startswith("dataplane/"):
            if not path.endswith((".go", "/go.mod", "/go.sum")) or any(
                word in path.lower() for word in ("authority", "handoff", "schema", "migration")
            ):
                return False
        else:
            remaining.add(path)
    return bool(paths) and (not remaining or supported_paths(remaining, allow_expansion=True))


def expand_candidate_go_schema(active, candidate, slot, *, fresh, private_network, manifest):
    """Exactly reviewed dormant Go DDL under the existing runtime writer lease."""
    import json

    network = {"private_network": private_network}
    require(fresh() and _active_revision(active["slot"], **network) == active["revision"]
            and _active_revision(slot, **network) == candidate["revision"],
            "Go forward active/candidate identity changed")
    args = ["exec", slot, "python", "manage.py", "production_expand_go_schema",
            "--manifest-json", go_forward.canonical(manifest), "--no-color"]

    def report(raw):
        result = json.loads(raw)
        require(type(result) is dict and set(result) == {
            "database", "target_id", "catalog_sha256", "manifest_sha256", "state",
        } and result["database"] == manifest["database"]
            and result["target_id"] == manifest["target_id"]
            and result["manifest_sha256"] == go_forward.digest(manifest)
            and result["state"] in ("pending", "installed")
            and result["catalog_sha256"] == manifest[
                "pre_catalog_sha256" if result["state"] == "pending" else "post_catalog_sha256"
            ], "Invalid exact Go forward report")
        return result

    initial = report(_docker(args, 45))
    if initial["state"] == "pending":
        require(fresh() and _active_revision(slot, **network) == candidate["revision"],
                "Go forward candidate changed before write")
        applied = report(_docker([*args, "--apply-manifest", go_forward.digest(manifest)], 180))
        require(applied["state"] == "installed", "Go forward schema not installed")
    require(report(_docker(args, 45))["state"] == "installed" and fresh(),
            "Go forward post-install identity or public readiness changed")


def prepare_runtime(host, active, candidate, migrations, *, go_manifest=None):
    """Prepare the complete stopped peer set without changing the serving route."""
    revision = candidate["revision"]
    base = FullStackHost(host, revision)
    require(base.require_recovery_fence(), "Install and verify the recovery unit first")
    require(not os.path.lexists(PENDING) and not os.path.lexists(base.route_journal)
            and not any(HOST_HOME.glob("full-stack-" + revision + "-*.json")),
            "Existing runtime transaction or receipt requires reconciliation")
    require(host.active() == active and host.public_healthy(active["slot"]),
            "Serving runtime changed before preparation")
    go = DockerEngine(GO_PROJECT, signal_dir=_private_dir(
        HOST_HOME / ("full-stack-go-signals-" + revision),
    ))
    old_go = {role: _exact_go_service(go, role)
              for role in (*INGRESS_ROLES, "go-worker")}
    gateway = _exact_go_service(go, "database-gateway")
    proxy = _exact_go_service(go, "egress-proxy")
    private, database = runtime_networks(go, old_go["go-api"], gateway, active["revision"])
    require(ingress_profile(go, "go-destination-probe",
                            old_go["go-destination-probe"], active["revision"]) == private,
            "Go ingress generations do not share the commissioned bridge")
    worker_profile(go, old_go["go-worker"], active["revision"])
    images = candidate["images"]
    for role in ("go", "go_egress"):
        _docker(["pull", images[role]], 180)
        image = go.image(images[role])
        require(images[role] in image["RepoDigests"]
                and image["Config"]["Labels"]["org.opencontainers.image.revision"] == revision,
                "Runtime image differs from the verified receipt")
    go_image = go.image(images["go"])
    slot = "hookstride-prod-private-candidate-" + revision[:7]

    def fresh():
        return (host.active() == active and host.public_healthy(active["slot"])
                and discover_runtime_release(host.github, active["revision"])
                == {"status": "verified", **candidate})

    require(fresh(), "Runtime receipt changed before staging")
    before_ready = None
    if migrations or go_manifest is not None:
        reviewed = load_host_manifest(
            HOST_HOME / "reviewed-forward-migration.json",
            HOST_HOME / "reviewed-forward-migration-proof.json",
            active=active, candidate=candidate, allowed_migrations=migrations,
            tree_loader=lambda: _revision_tree(host.github, candidate["revision"]),
        ) if migrations else None

        def before_ready():
            if migrations:
                expand_candidate_schema(
                    active, candidate, slot, fresh=fresh, allowed_migrations=migrations,
                    private_network=private, reviewed_manifest=reviewed,
                )
            if go_manifest is not None:
                expand_candidate_go_schema(active, candidate, slot, fresh=fresh,
                                           private_network=private, manifest=go_manifest)
    stage_private(active, candidate, slot, private_network=private, before_ready=before_ready)
    require(compatible(active, candidate, slot, private_network=private),
            "Runtime schema parity failed")
    services, django_image = base._preflight(
        candidate, slot, private_network=private, old_revision=active["revision"],
    )
    plan = {
        **candidate, "schema_version": 2,
        "old_revision": active["revision"], "old_slot": active["slot"], "new_slot": slot,
        "old": {role: services[role]["Id"] for role in ROLES},
        "new": {}, "gateway": services[GATEWAY]["Id"],
        "api_ids": {"old": base.engine.inspect(active["slot"])["Id"],
                    "new": base.engine.inspect(slot)["Id"]},
        "retained": {"go-database-gateway": gateway["Id"], "go-egress-proxy": proxy["Id"]},
    }
    plan["old"].update({role: obj["Id"] for role, obj in old_go.items()})
    retained = GoRetainedInfrastructure(go, _docker, database)
    require(retained.verify_retained(plan), "Retained Go infrastructure incompatible")
    require(fresh(), "Runtime receipt changed before peer preparation")
    for role in INGRESS_ROLES:
        plan["new"][role] = go.create_ingress_peer(
            role, old_go[role], images["go"], go_image["Id"], revision,
        )
    plan["new"]["go-worker"] = go.create_peer(
        "go-worker", old_go["go-worker"], images["go"], go_image["Id"], revision,
    )
    for role in ROLES:
        plan["new"][role] = base.engine.create_peer(
            role, services[role], candidate["image"], django_image["Id"], revision,
            previous_revision=active["revision"],
        )
    validate(plan)
    adapter = RuntimeFullStackHost(
        host, plan, private_network=private, database_network=database,
    )
    require(adapter.validate_prepared(plan), "Runtime candidate preflight refused")
    return adapter, plan


def runtime_recovery_adapter(host, plan):
    # The journal identifies both old ingress and the retained gateway even
    # after routing moves or the previous ingress has been drained.
    go = DockerEngine(GO_PROJECT)
    api = go.inspect(plan["old"]["go-api"])
    gateway = go.inspect(plan["retained"]["go-database-gateway"])
    require(api["Id"] == plan["old"]["go-api"]
            and gateway["Id"] == plan["retained"]["go-database-gateway"],
            "Runtime recovery identity changed")
    private, database = runtime_networks(go, api, gateway, plan["old_revision"])
    return RuntimeFullStackHost(host, plan, private_network=private, database_network=database)


def superseded_runtime_plan(current, previous):
    """Only the exact committed predecessor may authorize cleanup."""
    validate(current)
    validate(previous)
    if not all(plan.get("schema_version") == 2 and "api_ids" in plan
               for plan in (current, previous)):
        return None
    require(previous["revision"] == current["old_revision"]
            and previous["new_slot"] == current["old_slot"]
            and previous["new"] == current["old"]
            and previous["api_ids"]["new"] == current["api_ids"]["old"]
            and previous["retained"] == current["retained"]
            and previous["gateway"] == current["gateway"],
            "Runtime cleanup receipts do not form an exact generation chain")
    protected = {
        *current["old"].values(), *current["new"].values(), *current["retained"].values(),
        *current["api_ids"].values(), current["gateway"],
    }
    obsolete = {*previous["old"].values(), previous["api_ids"]["old"]}
    require(not protected & obsolete, "Runtime cleanup overlaps a retained generation")
    return previous


def _obsolete_containers(adapter, previous):
    """Inventory only clean, managed peers; never delete commissioning artifacts."""
    old_revision = previous["old_revision"]
    for role in RUNTIME_ROLES:
        engine = adapter.ingress.engine if role.startswith("go-") else adapter.engine
        identity = previous["old"][role]
        obj = engine.find_exact(identity)
        if obj is None:
            continue
        labels = obj["Config"]["Labels"]
        if labels.get(MANAGED) != "true":
            continue
        require(obj["Id"] == identity
                and obj["Name"] == "/hookstride-prod-managed-" + role + "-" + old_revision[:7]
                and labels.get("org.opencontainers.image.revision") == old_revision,
                "Obsolete managed service identity changed")
        require_stopped_peer(engine, role, identity)
        yield engine, identity

    identity = previous["api_ids"]["old"]
    obj = adapter.engine.find_exact(identity)
    if obj is not None and obj["Config"]["Labels"].get(MANAGED_LABEL) == "true":
        require(obj["Id"] == identity and obj["Name"] == "/" + previous["old_slot"]
                and obj["Config"]["Labels"].get("org.opencontainers.image.revision") == old_revision
                and obj["State"].get("Restarting") is False and obj["State"].get("Dead") is False,
                "Obsolete managed Django API identity changed")
        _profile(obj, private_network=adapter.private_network)
        require_cleanly_stopped(obj)
        yield adapter.engine, identity


def cleanup_retired_runtime(host, active):
    """Keep active and previous generations; remove only their exact predecessor.

    Called under the shared writer lease before staging. A crash during removal
    can be retried from the unchanged private committed receipt chain.
    """
    require(not os.path.lexists(PENDING), "Pending rollout prohibits cleanup")
    current_path = HOST_HOME / ("full-stack-" + active["revision"] + "-committed.json")
    if not os.path.lexists(current_path):
        return
    record = Journal(current_path).read()
    current = record["plan"]
    require(record["state"] == "committed" and current["revision"] == active["revision"]
            and current["new_slot"] == active["slot"], "Current cleanup receipt mismatch")
    if current.get("schema_version") != 2 or "api_ids" not in current:
        return
    previous_path = HOST_HOME / ("full-stack-" + current["old_revision"] + "-committed.json")
    if not os.path.lexists(previous_path):
        return
    record = Journal(previous_path).read()
    require(record["state"] == "committed", "Predecessor cleanup receipt is not committed")
    previous = superseded_runtime_plan(current, record["plan"])
    if previous is None:
        return
    adapter = runtime_recovery_adapter(host, current)
    targets = list(_obsolete_containers(adapter, previous))
    if not targets:
        return
    require(adapter.verify_release(current) and adapter.verify_ingress_retired(current),
            "Serving or retained generation is not verified")
    require(host.active() == active and host.public_healthy(active["slot"]),
            "Serving runtime changed before obsolete generation cleanup")
    for engine, identity in targets:
        engine.remove_stopped(identity)
    require(host.active() == active and host.public_healthy(active["slot"]),
            "Serving runtime changed during obsolete generation cleanup")


def ensure_runtime_proxy_bridge(active, *, apply_changes):
    """Called only beneath the existing runtime writer lock."""
    engine = DockerEngine(GO_PROJECT)
    api = _exact_go_service(engine, "go-api")
    gateway = _exact_go_service(engine, "database-gateway")
    private, database = runtime_networks(engine, api, gateway, active["revision"])
    pin = proxy_attachment.read_pin(HOST_HOME / "production-proxy-private-bridge.json")
    require(private == proxy_attachment.PRIVATE_NAME, "Unexpected private ingress bridge name")
    forbidden = {database, DB_BRIDGE, EGRESS_BRIDGE, PROJECT + "_egress",
                 PROJECT + "_backend"}
    proxy_attachment.ensure(
        pin, engine.network(private),
        inspect_proxy=lambda: engine.inspect(proxy_attachment.PROXY_NAME),
        inspect_network=lambda: engine.network(private),
        connect=lambda network_id, container_id: _docker(
            ["network", "connect", network_id, container_id], 15,
        ),
        forbidden=forbidden, apply=apply_changes,
    )


def run_runtime(host, github, *, apply_changes=False, explicit=None):
    with host.lock():
        host.reconcile(apply=False)
        active = host.active()
        ensure_runtime_proxy_bridge(active, apply_changes=apply_changes)
        require(host.public_healthy(active["slot"]), "Current runtime unhealthy")
        if apply_changes:
            cleanup_retired_runtime(host, active)
        found = discover_runtime_release(github, active["revision"])
        if found["status"] != "verified":
            return found["status"]
        candidate = {key: value for key, value in found.items() if key != "status"}
        revision = candidate["revision"]
        if explicit is not None:
            require(explicit == revision, "Operator approval is not current main")
        paths = changed_paths(github, active["revision"], revision)
        go_manifest = None
        if go_forward.forward_paths(paths):
            go_manifest = go_forward.load_host_manifest(
                HOST_HOME / "reviewed-go-forward.json",
                HOST_HOME / "reviewed-go-forward-proof.json",
                active=active, candidate=candidate, changed=paths,
                old_tree=_revision_tree(github, active["revision"]),
                tree=_revision_tree(github, revision),
            )
        # Application source is released through the verified image and runtime
        # transaction, not a host-side list of feature filenames. Infrastructure
        # changes and schema writes still require their separate authority.
        testing_schedule = reviewed_testing_schedule(
            host.github, active["revision"], revision, paths,
        )
        isolated = set()
        if build_isolation_candidates(paths):
            isolated = isolated_build_paths(paths, _revision_tree(github, revision))
        admission_paths = without_reviewed_nonruntime_artifacts(
            host.github, active["revision"], revision, paths - isolated,
        )
        verified_go_paths = ({entry["path"] for entry in go_manifest["files"]}
                             if go_manifest is not None else set())
        require(bool(paths) and (not admission_paths or application_scope(
            admission_paths, verified_go_paths=verified_go_paths,
            reviewed_settings=testing_schedule,
            host_paths=HOST_CONTROL | HOST_FILES | OFFLINE_REVIEW_FILES,
        )), "Release includes unrecognized infrastructure or schema changes")
        migrations = new_migration_files(github, active["revision"], revision, paths)
        if not apply_changes:
            return "eligible-for-runtime-staging"
        adapter, plan = (prepare_runtime(host, active, candidate, migrations) if go_manifest is None
                         else prepare_runtime(host, active, candidate, migrations,
                                              go_manifest=go_manifest))
    result = apply(adapter, Journal(PENDING), plan, approved_revision=revision)
    require(finish(host) == result, "Terminal runtime reconciliation failed")
    return result


def finish(host):
    journal = Journal(PENDING)
    record = journal.read()
    plan = record["plan"]
    if plan.get("schema_version") == 2:
        require(isinstance(host, RuntimeProductionHost), "Runtime recovery requires dual route")
        with host.lock():
            adapter = runtime_recovery_adapter(host, plan)
    else:
        require(not isinstance(host, RuntimeProductionHost), "Legacy journal cannot own dual route")
        adapter = FullStackHost(host, plan["revision"])
    result = recover(adapter, journal)
    with host.lock():
        record = journal.read()
        require(record["state"] == result, "Full-stack journal changed")
        terminal = HOST_HOME / ("full-stack-" + adapter.revision + "-" + result + ".json")
        require(not os.path.lexists(terminal), "Existing full-stack receipt")
        os.rename(PENDING, terminal)
        _dirsync(HOST_HOME)
    return result


def run_full_stack(host, github, explicit=None):
    with host.lock():
        host.reconcile(apply=False)
        active = host.active()
        require(host.public_healthy(active["slot"]), "Current production route unhealthy")
        found = discover_release(github, active["revision"])
        if found["status"] != "verified":
            return found["status"]
        candidate = {key: value for key, value in found.items() if key != "status"}
        revision = candidate["revision"]
        if explicit is not None:
            require(explicit == revision, "Operator approval is not current main")
        paths = changed_paths(github, active["revision"], revision)
        admission_paths = without_reviewed_nonruntime_artifacts(
            github, active["revision"], revision, paths,
        )
        require(supported_paths(admission_paths, allow_expansion=True),
                "Runtime diff requires manual release planning")
        migrations = new_migration_files(github, active["revision"], revision, paths)
        adapter = FullStackHost(host, revision)
        plan = adapter.prepare(active, candidate, migrations=migrations)
    result = apply(adapter, Journal(PENDING), plan, approved_revision=revision)
    require(finish(host) == result, "Terminal full-stack reconciliation failed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--recover", action="store_true")
    mode.add_argument("--full-stack", metavar="SHA")
    args = parser.parse_args()
    require(os.geteuid() == 0, "Run only as the trusted root controller")
    try:
        if os.path.lexists(PENDING):
            require(args.apply or args.recover or args.full_stack,
                    "Read-only invocation cannot recover a pending transaction")
            outcome = finish(current_host())
        elif args.recover:
            host = current_host()
            with host.lock():
                outcome = host.reconcile(apply=True) or "current"
        else:
            github = GitHub(os.environ["HOOKSTRIDE_GITHUB_READ_TOKEN"])
            host = current_host(github)
            if isinstance(host, RuntimeProductionHost):
                outcome = run_runtime(
                    host, github, apply_changes=bool(args.apply or args.full_stack),
                    explicit=args.full_stack,
                )
            elif args.full_stack:
                outcome = run_full_stack(host, github, args.full_stack)
            else:
                status, revision = run_once(host, github, discover_release, apply=args.apply)
                outcome = status
                if (status == "full-stack-review" and args.apply
                        and os.environ.get("HOOKSTRIDE_FULL_STACK_AUTOMATIC") == "1"):
                    outcome = run_full_stack(host, github)
                print("Managed API observed revision=" + revision, flush=True)
        print("Managed production rollout result=" + outcome, flush=True)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError,
            subprocess.SubprocessError):
        print("Managed full-stack rollout refused; inspect private journal.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

