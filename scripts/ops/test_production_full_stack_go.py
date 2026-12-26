"""Exercise exact Go ingress selection and retirement with a fake Engine."""
import copy
import hashlib
import io
import tarfile
import unittest
from unittest.mock import Mock, patch

from production_full_stack_docker import GO_PROJECT, clone_request, ingress_name, ingress_request
from production_full_stack_go import (
    DB_BRIDGE,
    EGRESS_BRIDGE,
    PROXY_CONFIG_PATH,
    PROXY_CONFIG_SHA,
    PROXY_UPLINK,
    WORKER_FLAGS,
    GoIngressLifecycle,
    GoRetainedInfrastructure,
    GoWorkerLifecycle,
    _proxy_layer_semantics,
    default_snakeoil_drift,
    prove_proxy_snakeoil,
    same_direct_tls_database,
)
from production_full_stack_transaction import INGRESS_ROLES

OLD, NEW = "a" * 40, "b" * 40
IMAGE = "sha256:" + "c" * 64
DIGEST = "ghcr.io/quarj0/hookstride-production-go@sha256:" + "d" * 64
PRIVATE = "private-ingress"


def profile(role, identity, revision):
    edge = DB_BRIDGE if role == "go-api" else EGRESS_BRIDGE
    name = ingress_name(role, revision)
    return {
        "Id": identity, "Name": "/" + name, "Image": "sha256:" + "e" * 64,
        "Config": {
            "Image": "old@sha256:" + "e" * 64,
            "Hostname": name, "User": "65532:65532",
            "Entrypoint": ["/hookstride-data-plane"],
            "Cmd": ["serve-production-ingress" if role == "go-api" else "serve-probes"],
            "Env": [
                "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://hookstride-production-go-egress:3128",
            ],
            "Labels": {"org.opencontainers.image.revision": revision,
                       "com.docker.compose.project": GO_PROJECT,
                       "com.docker.compose.service": role, "traefik.enable": "false"},
        },
        "HostConfig": {
            "Privileged": False, "ReadonlyRootfs": True, "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"], "NetworkMode": edge,
            "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
        },
        "Mounts": ([{"Type": "bind", "Source": "/data/ca.crt",
                     "Destination": "/run/hookstride-db/ca.crt", "RW": False}]
                   if role == "go-api" else []),
        "NetworkSettings": {"Networks": {
            key: {"IPAMConfig": None, "Aliases": [name]}
            for key in (edge, PRIVATE)
        }},
        "State": {"Status": "running", "Running": True, "Restarting": False,
                  "Dead": False, "OOMKilled": False, "ExitCode": 0, "Error": ""},
    }


class FakeEngine:
    project = GO_PROJECT

    def __init__(self, plan):
        self.objects = {}
        self.actions = []
        for role in INGRESS_ROLES:
            old = profile(role, plan["old"][role], OLD)
            request = ingress_request(old, DIGEST, NEW, role)
            new = copy.deepcopy(old)
            new.update(
                Id=plan["new"][role], Name="/" + ingress_name(role, NEW), Image=IMAGE,
                Config={**old["Config"], "Image": DIGEST, "Labels": request["Labels"]},
                HostConfig=request["HostConfig"],
                NetworkSettings={"Networks": request["NetworkingConfig"]["EndpointsConfig"]},
                State={**old["State"], "Running": False, "Status": "created"},
            )
            self.objects[old["Id"]] = old
            self.objects[new["Id"]] = new
        self.external = None

    def image(self, digest):
        return {"Id": IMAGE, "RepoDigests": [DIGEST],
                "Config": {"Labels": {"org.opencontainers.image.revision": NEW}}}

    def network(self, name):
        return {"Name": name, "Driver": "bridge", "Internal": name != self.external,
                "EnableIPv6": False}

    def inspect(self, identity):
        return self.objects[identity]

    def containers(self, role):
        return [obj for obj in self.objects.values() if obj["State"]["Running"] and
                obj["Config"]["Labels"]["com.docker.compose.service"] == role]

    def term_ready(self, identity):
        return self.objects[identity]["State"]["Running"]

    def start_ingress_peer(self, role, identity, previous, image_id, revision):
        assert self.objects[previous]["State"]["Running"]
        self.objects[identity]["State"].update(Running=True, Status="running")
        self.actions.append(("start", identity))

    def set_restart_policy(self, identity, policy):
        self.objects[identity]["HostConfig"]["RestartPolicy"]["Name"] = policy

    def stop(self, role, identity):
        obj = self.objects[identity]
        obj["State"].update(Running=False, Status="exited")
        self.set_restart_policy(identity, "no")
        self.actions.append(("stop", identity))


class GoIngressTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "revision": NEW, "old_revision": OLD, "images": {"go": DIGEST},
            "old_slot": "hookstride-prod-private-candidate-" + OLD[:7],
            "new_slot": "hookstride-prod-private-candidate-" + NEW[:7],
            "old": {role: f"{i:064x}" for i, role in enumerate(INGRESS_ROLES, 1)},
            "new": {role: f"{i:064x}" for i, role in enumerate(INGRESS_ROLES, 3)},
        }
        self.engine = FakeEngine(self.plan)
        self.docker = Mock()
        self.route = self.plan["old_slot"]
        self.host = GoIngressLifecycle(self.engine, self.docker, lambda slot: slot == self.route)

    def test_staging_checks_real_readiness_and_preserves_previous_ingress(self):
        self.host.start_candidate_ingress(self.plan)
        self.assertTrue(self.host.verify_previous_ingress(self.plan))
        self.assertTrue(self.host.verify_candidate_ingress(self.plan))
        for role, command in (("go-api", "check-health"),
                              ("go-destination-probe", "check-probe-health")):
            identity = self.plan["new"][role]
            self.docker.assert_any_call(["exec", identity, "/hookstride-data-plane", command], 10)
            self.docker.assert_any_call(["exec", identity, "/hookstride-data-plane",
                                         "check-worker-network"], 10)

    def test_old_ingress_cannot_retire_before_route_switch(self):
        self.host.start_candidate_ingress(self.plan)
        with self.assertRaisesRegex(ValueError, "verified serving route"):
            self.host.retire_previous_ingress(self.plan)
        self.assertTrue(self.host.verify_previous_ingress(self.plan))
        self.route = self.plan["new_slot"]
        self.host.retire_previous_ingress(self.plan)
        self.assertTrue(self.host.verify_ingress_retired(self.plan))

    def test_rollback_stops_only_candidate_ingress(self):
        self.host.start_candidate_ingress(self.plan)
        self.host.discard_candidate_ingress(self.plan)
        self.assertTrue(self.host.verify_previous_ingress(self.plan))
        self.assertTrue(all(not self.engine.inspect(identity)["State"]["Running"]
                            for identity in self.plan["new"].values()))

    def test_refuses_external_bridge_and_shared_alias(self):
        self.engine.external = PRIVATE
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.host.verify_previous_ingress(self.plan)
        self.engine.external = None
        candidate = self.engine.inspect(self.plan["new"]["go-api"])
        candidate["NetworkSettings"]["Networks"][PRIVATE]["Aliases"] += ["shared"]
        with self.assertRaisesRegex(ValueError, "generation-specific"):
            self.host.verify_previous_ingress(self.plan)

    def test_refuses_third_ingress_and_missing_filtering_proxy(self):
        other = profile("go-api", "f" * 64, "f" * 40)
        self.engine.objects[other["Id"]] = other
        with self.assertRaisesRegex(ValueError, "third ingress"):
            self.host.verify_previous_ingress(self.plan)
        del self.engine.objects[other["Id"]]
        old = self.engine.inspect(self.plan["old"]["go-destination-probe"])
        old["Config"]["Env"] = []
        with self.assertRaisesRegex(ValueError, "filtering proxy"):
            self.host.verify_previous_ingress(self.plan)


class GoWorkerTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "revision": NEW, "old_revision": OLD, "images": {"go": DIGEST},
            "old": {"go-worker": "1" * 64}, "new": {"go-worker": "2" * 64},
        }
        self.engine = FakeEngine({
            "old": {role: f"{i:064x}" for i, role in enumerate(INGRESS_ROLES, 3)},
            "new": {role: f"{i:064x}" for i, role in enumerate(INGRESS_ROLES, 5)},
        })
        self.engine.objects.clear()
        self.old_id, self.new_id = self.plan["old"]["go-worker"], self.plan["new"]["go-worker"]
        old = profile("go-api", self.old_id, OLD)
        old["Name"] = "/hookstride-prod-managed-go-worker-" + OLD[:7]
        old["Config"].update(
            Cmd=["deliver-production-fleet"],
            Healthcheck={"Test": ["CMD", "/hookstride-data-plane", "check-fleet-worker"]},
            Env=[key + "=" + value for key, value in WORKER_FLAGS.items()] +
                ["HOOKSTRIDE_GO_FLEET_TARGET_ID=11111111-1111-1111-1111-111111111111"],
        )
        old["Config"]["Labels"]["com.docker.compose.service"] = "go-worker"
        old["NetworkSettings"]["Networks"] = {
            key: {"IPAMConfig": None, "Aliases": ["go-worker"]}
            for key in (DB_BRIDGE, EGRESS_BRIDGE)
        }
        request = clone_request(old, DIGEST, NEW)
        new = copy.deepcopy(old)
        new.update(
            Id=self.new_id, Image=IMAGE, Name="/hookstride-prod-managed-go-worker-" + NEW[:7],
            Config={**old["Config"], "Image": DIGEST, "Labels": request["Labels"]},
            HostConfig=request["HostConfig"],
            State={**old["State"], "Running": False, "Status": "created"},
        )
        self.engine.objects = {self.old_id: old, self.new_id: new}
        def start(role, identity, peer):
            assert not self.engine.inspect(peer)["State"]["Running"]
            self.engine.inspect(identity)["State"].update(Running=True, Status="running")
        self.engine.start = Mock(side_effect=start)
        self.docker = Mock()
        self.host = GoWorkerLifecycle(self.engine, self.docker)

    def test_replacement_and_rollback_require_exclusive_worker_and_live_readiness(self):
        self.assertTrue(self.host.verify_worker(self.plan, "old"))
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.host.ensure_running(self.plan, self.new_id, self.old_id)
        self.host.ensure_stopped(self.plan, self.old_id)
        self.host.ensure_running(self.plan, self.new_id, self.old_id)
        self.docker.assert_any_call(
            ["exec", self.new_id, "/hookstride-data-plane", "check-fleet-worker"], 10,
        )
        self.host.ensure_stopped(self.plan, self.new_id)
        self.host.ensure_running(self.plan, self.old_id, self.new_id)
        self.assertTrue(self.host.verify_worker(self.plan, "old"))

    def test_worker_profile_rejects_network_and_authority_drift(self):
        self.engine.external = DB_BRIDGE
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.host.verify_worker(self.plan, "old")
        self.engine.external = None
        self.engine.inspect(self.new_id)["Config"]["Env"].remove(
            "HOOKSTRIDE_GO_REQUIRE_DELIVERY_AUTHORITY=1")
        with self.assertRaisesRegex(ValueError, "fleet binding"):
            self.host.ensure_stopped(self.plan, self.old_id)
        self.assertTrue(self.engine.inspect(self.old_id)["State"]["Running"])

    def test_refuses_third_worker_or_unverified_image(self):
        other = copy.deepcopy(self.engine.inspect(self.old_id))
        other["Id"] = "f" * 64
        self.engine.objects[other["Id"]] = other
        with self.assertRaisesRegex(ValueError, "concurrent"):
            self.host.ensure_stopped(self.plan, self.old_id)
        del self.engine.objects[other["Id"]]
        self.engine.image = Mock(return_value={"RepoDigests": []})
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.host.ensure_stopped(self.plan, self.old_id)

    def test_health_failure_is_not_success(self):
        self.docker.side_effect = RuntimeError("not ready")
        with self.assertRaisesRegex(RuntimeError, "not ready"):
            self.host.verify_worker(self.plan, "old")


DIRECT_DSN = (
    "postgresql://control:p%40ss@db.example.com:5432/hookstride"
    "?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt"
)
EQUIVALENT_DSN = (
    "postgresql://%63ontrol:p%40ss@DB.EXAMPLE.COM/hook%73tride"
    "?sslrootcert=%2frun%2fhookstride-db%2fca.crt&sslmode=verify%2Dfull"
)


class DirectGatewayBindingTests(unittest.TestCase):
    def test_only_equivalent_uri_representation_is_accepted(self):
        self.assertTrue(same_direct_tls_database(DIRECT_DSN, EQUIVALENT_DSN))
        self.assertTrue(same_direct_tls_database(DIRECT_DSN, DIRECT_DSN))
        self.assertTrue(same_direct_tls_database(
            DIRECT_DSN.replace("p%40ss", "p:ss"),
            EQUIVALENT_DSN.replace("p%40ss", "p%3Ass"),
        ))

    def test_different_identity_scope_or_tls_is_refused(self):
        for changed in (
            DIRECT_DSN.replace("control:", "another:"),
            DIRECT_DSN.replace("p%40ss", "other"),
            DIRECT_DSN.replace("db.example.com", "foreign.example.com"),
            DIRECT_DSN.replace(":5432", ":5433"),
            DIRECT_DSN.replace("/hookstride?", "/foreign?"),
            DIRECT_DSN.replace("verify-full", "require"),
            DIRECT_DSN.replace("ca.crt", "other.crt"),
            DIRECT_DSN.replace("postgresql://", "postgres://"),
        ):
            with self.subTest(changed=changed):
                self.assertFalse(same_direct_tls_database(DIRECT_DSN, changed))

    def test_ambient_port_routing_or_startup_defaults_are_not_equivalent(self):
        self.assertTrue(same_direct_tls_database(DIRECT_DSN, EQUIVALENT_DSN,
                                                right_env={"PGPORT": "5432"}))
        for env in ({"PGPORT": "6432"}, {"PGSERVICE": "fixture"},
                    {"PGOPTIONS": "-c role=foreign"}, {"PGHOSTADDR": "127.0.0.1"},
                    {"PGSSLCERT": "/other/client.crt"}):
            with self.subTest(env=env):
                self.assertFalse(same_direct_tls_database(DIRECT_DSN, EQUIVALENT_DSN,
                                                         right_env=env))
                self.assertFalse(same_direct_tls_database(DIRECT_DSN, EQUIVALENT_DSN,
                                                         left_env=env))

    def test_identical_unsafe_uris_are_not_treated_as_compatible(self):
        for invalid in (
            DIRECT_DSN + "&sslmode=verify-full", DIRECT_DSN + "&sslrootcert=/other",
            DIRECT_DSN + "&hostaddr=127.0.0.1", DIRECT_DSN + "&host=foreign",
            DIRECT_DSN + "&user=other", DIRECT_DSN + "&service=foo",
            DIRECT_DSN + "&options=-c%20role%3Dother",
            DIRECT_DSN + "&application_name=extra",
            DIRECT_DSN + "#", DIRECT_DSN + "%", DIRECT_DSN + "%ZZ",
            DIRECT_DSN.replace("postgresql://", "POSTGRESQL://"),
            DIRECT_DSN.replace("p%40ss", "p%00ss"),
            DIRECT_DSN.replace("p%40ss", "p%FFss"),
            DIRECT_DSN.replace("control:", "control%2F:"),
            DIRECT_DSN.replace("/hookstride?", "/hook%2Fstride?"),
            DIRECT_DSN.replace("db.example.com", "db.example.com,other"),
            DIRECT_DSN.replace("db.example.com", "%2Ftmp%2Fsocket"),
            DIRECT_DSN.replace(":5432", ":"),
            DIRECT_DSN.replace(":5432", ":05432"),
            DIRECT_DSN.replace(":5432", ":65536"),
            DIRECT_DSN.replace("db.example.com", "127.1"),
            " " + DIRECT_DSN, DIRECT_DSN.replace("db.example.com", "db.\nexample.com"),
        ):
            with self.subTest(invalid=invalid):
                self.assertFalse(same_direct_tls_database(invalid, invalid))


def config_layer(content, *, timestamp=1, mode=0o644, extra=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as archive:
        for name in ("etc", "etc/squid"):
            member = tarfile.TarInfo(name)
            member.type = tarfile.DIRTYPE
            member.mode = 0o755
            member.mtime = timestamp
            archive.addfile(member)
        member = tarfile.TarInfo(PROXY_CONFIG_PATH)
        member.mode = mode
        member.size = len(content)
        member.mtime = timestamp
        archive.addfile(member, io.BytesIO(content))
        if extra:
            member = tarfile.TarInfo(extra)
            member.size = 1
            archive.addfile(member, io.BytesIO(b"x"))
    raw = out.getvalue()
    return raw, "sha256:" + hashlib.sha256(raw).hexdigest()


class ProxyTimestampProofTests(unittest.TestCase):
    def test_only_timestamps_may_differ(self):
        a = config_layer(b"same config", timestamp=1)
        b = config_layer(b"same config", timestamp=2)
        self.assertNotEqual(a[1], b[1])
        self.assertEqual(_proxy_layer_semantics(*a), _proxy_layer_semantics(*b))
        changed = config_layer(b"other config", timestamp=2)
        self.assertNotEqual(_proxy_layer_semantics(*a), _proxy_layer_semantics(*changed))
        chmod = config_layer(b"same config", mode=0o666)
        self.assertNotEqual(_proxy_layer_semantics(*a), _proxy_layer_semantics(*chmod))
        with self.assertRaisesRegex(ValueError, "digest changed"):
            _proxy_layer_semantics(a[0], b[1])
        with self.assertRaisesRegex(ValueError, "Unexpected proxy config layer member"):
            _proxy_layer_semantics(*config_layer(b"same config", extra="usr/bin/executable"))

    def test_only_exact_base_generated_artifacts_allowed(self):
        alias = "/etc/ssl/certs/02546518.0"
        changes = ["C /etc", "C /etc/ssl", "C /etc/ssl/certs", "A " + alias,
                   "A /etc/ssl/certs/ssl-cert-snakeoil.pem", "C /etc/ssl/private",
                   "A /etc/ssl/private/ssl-cert-snakeoil.key"]
        self.assertEqual(default_snakeoil_drift(changes), alias)
        self.assertIsNone(default_snakeoil_drift(["C /var/log/squid"]))
        for invalid in (changes[:-1], changes + ["C /etc/ssl/certs/ca-certificates.crt"],
                        changes + ["C /usr/sbin/squid"], changes + ["A " + alias]):
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                default_snakeoil_drift(invalid)
        docker = Mock()
        docker.side_effect = [(PROXY_CONFIG_SHA + "  /etc/squid/squid.conf\n").encode(), b""]
        prove_proxy_snakeoil(docker, "proxy", {"Config": {"Entrypoint": ["/entrypoint.sh"]}}, alias)
        self.assertEqual(docker.call_args_list[-1].args[0][-2:], ["/entrypoint.sh", alias])
        self.assertIn("stat -c", docker.call_args_list[-1].args[0][-4])
        self.assertNotIn("cat \"$key\"", docker.call_args_list[-1].args[0][-4])
        docker.side_effect = [b"wrong  /etc/squid/squid.conf\n"]
        with self.assertRaisesRegex(ValueError, "CONNECT-only"):
            prove_proxy_snakeoil(docker, "proxy", {"Config": {"Entrypoint": ["/entrypoint.sh"]}},
                                 alias)


class RetainedInfrastructureTests(unittest.TestCase):
    def setUp(self):
        self.gateway, self.proxy = "3" * 64, "4" * 64
        self.plan = {
            "revision": NEW, "new_slot": "candidate",
            "retained": {"go-database-gateway": self.gateway, "go-egress-proxy": self.proxy},
            "images": {"go_egress": "ghcr.io/quarj0/hookstride-production-go-egress@sha256:"
                       + "d" * 64},
        }
        self.engine = Mock(project=GO_PROJECT)
        gateway = profile("go-api", self.gateway, OLD)
        gateway["Config"]["Labels"]["com.docker.compose.service"] = "database-gateway"
        gateway["Config"].update(
            Cmd=["python", "deploy/egress/database_gateway.py"],
            Env=["DATABASE_URL=" + DIRECT_DSN, "DATABASE_GATEWAY_BIND_HOST=10.240.246.4"],
        )
        gateway["NetworkSettings"]["Networks"] = {
            DB_BRIDGE: {"IPAddress": "10.240.246.4",
                        "IPAMConfig": {"IPv4Address": "10.240.246.4"}},
            "database": {},
        }
        proxy = profile("go-api", self.proxy, OLD)
        proxy["Config"]["Labels"]["com.docker.compose.service"] = "egress-proxy"
        proxy["HostConfig"]["NetworkMode"] = EGRESS_BRIDGE
        proxy["Mounts"] = []
        proxy["NetworkSettings"]["Networks"] = {
            EGRESS_BRIDGE: {"Aliases": ["hookstride-production-go-egress"]},
            PROXY_UPLINK: {},
        }
        for obj in (gateway, proxy):
            obj["State"]["Health"] = {"Status": "healthy"}
        candidate = copy.deepcopy(gateway)
        candidate["Config"]["Env"] = ["DATABASE_URL=" + EQUIVALENT_DSN]
        self.objects = {self.gateway: gateway, self.proxy: proxy, "candidate": candidate}
        self.engine.inspect.side_effect = self.objects.__getitem__
        self.engine.network.side_effect = lambda name: {
            "Name": name, "Driver": "bridge", "Internal": name != PROXY_UPLINK,
            "EnableIPv6": False,
        }
        self.image = {
            "Id": proxy["Image"], "RepoDigests": [self.plan["images"]["go_egress"]],
            "Config": {"Labels": {"org.opencontainers.image.revision": NEW}, "Cmd": ["squid"]},
            "RootFS": {"Layers": ["fixture"]}, "Os": "linux", "Architecture": "amd64",
        }
        self.engine.image.side_effect = lambda _: copy.deepcopy(self.image)
        self.proxy_diff = b""
        self.signature = b"same"
        self.duplicate = False

        def docker(args, timeout):
            if args[0] == "ps":
                identity = self.gateway if args[-1].endswith("database-gateway") else self.proxy
                return (identity + "\n" + (identity + "\n" if self.duplicate else "")).encode()
            if args[0] == "diff":
                return self.proxy_diff
            if args[1] == "candidate":
                return self.signature
            return b"same"

        self.docker = Mock(side_effect=docker)
        self.host = GoRetainedInfrastructure(self.engine, self.docker, "database")

    def test_retains_exact_healthy_dependencies_without_mutation(self):
        self.assertTrue(self.host.verify_retained(self.plan))
        self.assertTrue(all(call.args[0][0] in {"ps", "exec", "diff"}
                            for call in self.docker.call_args_list))
        self.engine.stop.assert_not_called()
        self.docker.assert_any_call([
            "exec", self.gateway, "python", "deploy/egress/database_gateway.py", "--check",
        ], 20)

    def test_timestamp_fallback_is_used_by_retained_adapter_and_live_config_checked(self):
        def images(identity):
            image = copy.deepcopy(self.image)
            if identity == self.plan["images"]["go_egress"]:
                image["RootFS"]["Layers"] = ["different"]
            return image

        self.engine.image.side_effect = images
        original = self.docker.side_effect

        def docker(args, timeout):
            if args[:3] == ["exec", self.proxy, "sha256sum"]:
                return (PROXY_CONFIG_SHA + "  /etc/squid/squid.conf\n").encode()
            return original(args, timeout)

        self.docker.side_effect = docker
        with patch("production_full_stack_go.retained_proxy_compatible",
                   return_value=True) as proof:
            self.assertTrue(self.host.verify_retained(self.plan))
            proof.assert_called_once()
        self.docker.assert_any_call(["exec", self.proxy, "sha256sum",
                                     "/etc/squid/squid.conf"], 15)
        self.engine.stop.assert_not_called()

    def test_refuses_different_retained_database_scope(self):
        self.objects["candidate"]["Config"]["Env"] = [
            "DATABASE_URL=" + EQUIVALENT_DSN.replace("hook%73tride", "foreign"),
        ]
        with self.assertRaisesRegex(ValueError, "database binding changed"):
            self.host.verify_retained(self.plan)
        self.engine.stop.assert_not_called()

    def test_refuses_ambient_retained_database_routing(self):
        self.objects["candidate"]["Config"]["Env"].append("PGPORT=6432")
        with self.assertRaisesRegex(ValueError, "database binding changed"):
            self.host.verify_retained(self.plan)
        self.engine.stop.assert_not_called()

    def test_refuses_duplicate_gateway_or_changed_address(self):
        self.duplicate = True
        with self.assertRaisesRegex(ValueError, "identity or health"):
            self.host.verify_retained(self.plan)
        self.duplicate = False
        self.objects[self.gateway]["NetworkSettings"]["Networks"][DB_BRIDGE]["IPAddress"] = (
            "10.240.246.5"
        )
        with self.assertRaisesRegex(ValueError, "topology"):
            self.host.verify_retained(self.plan)

    def test_refuses_gateway_code_or_proxy_filesystem_drift(self):
        self.signature = b"changed"
        with self.assertRaisesRegex(ValueError, "implementation changed"):
            self.host.verify_retained(self.plan)
        self.signature = b"same"
        self.proxy_diff = b"C /etc/squid/squid.conf\n"
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            self.host.verify_retained(self.plan)

    def test_refuses_changed_proxy_image_layers(self):
        def images(identity):
            image = copy.deepcopy(self.image)
            if identity == self.plan["images"]["go_egress"]:
                image["RootFS"]["Layers"] = ["different"]
            return image

        self.engine.image.side_effect = images
        with self.assertRaisesRegex(ValueError, "Proxy runtime changed"):
            self.host.verify_retained(self.plan)


if __name__ == "__main__":
    unittest.main()
