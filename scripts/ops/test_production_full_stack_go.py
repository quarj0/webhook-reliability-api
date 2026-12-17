"""Exercise exact Go ingress selection and retirement with a fake Engine."""
import copy
import unittest
from unittest.mock import Mock

from production_full_stack_docker import GO_PROJECT, ingress_name, ingress_request
from production_full_stack_go import DB_BRIDGE, EGRESS_BRIDGE, GoIngressLifecycle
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
            "Env": ["HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY=http://hookstride-production-go-egress:3128"],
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


if __name__ == "__main__":
    unittest.main()
