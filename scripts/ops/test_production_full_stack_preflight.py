"""Fixture checks for the read-only full-stack plan (never calls Docker)."""

import copy
import json
import unittest

from production_full_stack_preflight import COMMANDS, PROJECT, ROLES, build_plan

REVISION = "a" * 40
DIGEST = "ghcr.io/quarj0/hookstride-production-django@sha256:" + "b" * 64
OLD_IMAGE = "sha256:" + "c" * 64
NEW_IMAGE = "sha256:" + "d" * 64
EGRESS = PROJECT + "_egress"
BACKEND = PROJECT + "_backend"
ENV = [
    "DATABASE_URL=postgresql://example:synthetic-secret@db/test",
    "CELERY_BROKER_URL=redis://hookstride-production-redis:6379/0",
    "CELERY_RESULT_BACKEND=redis://hookstride-production-redis:6379/1",
    "CACHE_URL=redis://hookstride-production-redis:6379/2",
]


def container(i, role, networks):
    return {
        "Id": f"{i:064x}", "Image": OLD_IMAGE,
        "Name": "/" + role, "State": {"Running": True, "Restarting": False,
                                     "Health": {"Status": "healthy"}},
        "Config": {
            "Env": list(ENV), "WorkingDir": "/app", "User": "appuser",
            "Entrypoint": None, "Cmd": COMMANDS.get(role, []),
            "Labels": {"com.docker.compose.project": PROJECT,
                       "com.docker.compose.service": role},
        },
        "HostConfig": {"Privileged": False, "PortBindings": {}, "NetworkMode": "bridge",
                       "RestartPolicy": {"Name": "unless-stopped"}},
        "Mounts": [{"Type": "bind", "Destination": "/run/hookstride-db/ca.crt",
                    "RW": False, "Source": "/data/ca.crt"}],
        "NetworkSettings": {"Networks": networks},
    }


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {"revision": REVISION, "image": DIGEST, "run_id": 123, "run_attempt": 1}
        self.api = container(5, "api", {"coolify": {}})
        self.api["Image"] = NEW_IMAGE
        self.api["Name"] = "/hookstride-prod-private-candidate-" + REVISION[:7]
        self.api["Config"]["Labels"] = {"org.opencontainers.image.revision": REVISION,
                                       "traefik.enable": "false"}
        self.image = {"Id": NEW_IMAGE, "RepoDigests": [DIGEST],
                      "Config": {"Labels": {"org.opencontainers.image.revision": REVISION}}}
        self.services = {role: container(i + 1, role, {"coolify": {}})
                         for i, role in enumerate(ROLES)}
        worker = self.services["worker"]
        worker["NetworkSettings"]["Networks"] = {
            EGRESS: {"IPAddress": "10.240.242.2"}, BACKEND: {},
        }
        worker["Config"]["Env"] += [
            "HOOKSTRIDE_WORKER_ISOLATION=production", "POSTGRES_CONNECT_HOSTADDR=10.240.242.4",
            "POSTGRES_CONNECT_PORT=5432", "WEBHOOK_EGRESS_PROXY=http://10.240.242.3:3128",
        ]
        gateway = self.services["database-gateway"]
        gateway["NetworkSettings"]["Networks"][EGRESS] = {"IPAddress": "10.240.242.4"}
        gateway["Config"]["Env"].append("DATABASE_GATEWAY_BIND_HOST=10.240.242.4")
        self.networks = {EGRESS: {"Internal": True}, BACKEND: {"Internal": True},
                         "coolify": {"Internal": False}}

    def plan(self):
        return build_plan(self.receipt, self.api, self.image, self.services, self.networks)

    def test_valid_plan_redacts_secrets_and_does_not_authorize_apply(self):
        result = self.plan()
        self.assertFalse(result["apply_authorized"])
        self.assertEqual(set(result["services"]), set(ROLES))
        self.assertNotIn("synthetic-secret", json.dumps(result))
        self.assertNotIn("DATABASE_URL", json.dumps(result))

    def test_rejects_wrong_digest_or_revision(self):
        self.image["RepoDigests"] = []
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_worker_uplink_and_wrong_ip(self):
        saved = copy.deepcopy(self.services["worker"])
        self.services["worker"]["NetworkSettings"]["Networks"]["coolify"] = {}
        with self.assertRaises(ValueError):
            self.plan()
        self.services["worker"] = saved
        saved["NetworkSettings"]["Networks"][EGRESS]["IPAddress"] = "10.240.242.5"
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_noninternal_worker_network(self):
        self.networks[BACKEND]["Internal"] = False
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_broker_drift_and_duplicate_env(self):
        self.services["beat"]["Config"]["Env"].append("CACHE_URL=redis://wrong")
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_stopped_or_privileged_service(self):
        self.services["beat"]["State"]["Running"] = False
        with self.assertRaises(ValueError):
            self.plan()
        self.services["beat"]["State"]["Running"] = True
        self.services["beat"]["HostConfig"]["Privileged"] = True
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_missing_role(self):
        del self.services["beat"]
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_bad_gateway_health(self):
        self.services["database-gateway"]["State"]["Health"]["Status"] = "unhealthy"
        with self.assertRaises(ValueError):
            self.plan()

    def test_rejects_ca_drift(self):
        self.services["worker"]["Mounts"][0]["RW"] = True
        with self.assertRaises(ValueError):
            self.plan()


if __name__ == "__main__":
    unittest.main()
