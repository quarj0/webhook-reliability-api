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

    def runtime_fixture(self):
        self.publisher_fixture()
        private = "commissioned-go-private"
        old_revision = "e" * 40
        self.networks[private] = {
            "Name": private, "Driver": "bridge", "Internal": True, "EnableIPv6": False,
        }
        self.api["NetworkSettings"]["Networks"][private] = {}
        self.api["Config"]["Env"] += [
            "HOOKSTRIDE_GO_DASHBOARD_ORIGIN=http://hookstride-prod-managed-go-api-aaaaaaa:8088",
            "HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN="
            "http://hookstride-prod-managed-go-destination-probe-aaaaaaa:8088",
            "HOOKSTRIDE_GO_EVENT_API_ORIGIN=https://api.hookstride.com",
        ]
        for role in ("worker", "beat", "delivery-recovery"):
            self.services[role]["Config"]["Labels"]["org.opencontainers.image.revision"] = (
                old_revision
            )
        worker = self.services["worker"]
        worker["Config"]["Env"] += [
            "HOOKSTRIDE_GO_DASHBOARD_ORIGIN=http://hookstride-prod-managed-go-api-eeeeeee:8088",
            "HOOKSTRIDE_GO_EVENT_API_ORIGIN=https://api.hookstride.com",
        ]
        worker["NetworkSettings"]["Networks"][private] = {}
        return private, old_revision

    def publisher_fixture(self):
        pin = "12345678-1234-1234-1234-123456789abc"
        worker = self.services["worker"]["Config"]["Env"]
        beat = self.services["beat"]["Config"]["Env"]
        for env in (worker, beat):
            env.extend([
                "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN=hookstride_prod_go_worker",
                "HOOKSTRIDE_GO_FLEET_TARGET_ID=" + pin,
            ])
        worker.extend([
            "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN=hookstride_prod_go_legacy",
            "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN=hookstride_prod_go_publisher",
            "HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL="
            "postgresql://hookstride_prod_go_publisher:fixture-publisher-secret@db/test"
            "?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt",
        ])
        return worker, beat

    def test_publisher_preflight_preserves_only_worker_credential_and_redacts_plan(self):
        self.publisher_fixture()
        plan = self.plan()
        self.assertFalse(plan["apply_authorized"])
        self.assertNotIn("fixture-publisher-secret", json.dumps(plan))
        self.assertNotIn("HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL", json.dumps(plan))

    def test_publisher_preflight_rejects_missing_or_unsafe_publisher_credentials(self):
        worker, _ = self.publisher_fixture()
        original = list(worker)
        for replacement in (
            "",
            "postgresql://owner:fixture@db/test?sslmode=verify-full"
            "&sslrootcert=/run/hookstride-db/ca.crt",
            "postgresql://hookstride_prod_go_publisher:fixture@elsewhere/test"
            "?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt",
            "postgresql://hookstride_prod_go_publisher:fixture@db/test?sslmode=require"
            "&sslrootcert=/run/hookstride-db/ca.crt",
            "postgresql://hookstride_prod_go_publisher:fixture@db/test?sslmode=verify-full"
            "&sslrootcert=/run/hookstride-db/ca.crt&hostaddr=127.0.0.1",
        ):
            worker[:] = [
                value for value in original
                if not value.startswith("HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL=")
            ]
            if replacement:
                worker.append("HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL=" + replacement)
            with self.assertRaisesRegex(ValueError, "production database URI|publisher requires"):
                self.plan()

    def test_publisher_preflight_rejects_credential_leak_and_mismatched_beat(self):
        _, beat = self.publisher_fixture()
        self.api["Config"]["Env"].append("HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD=private")
        with self.assertRaisesRegex(ValueError, "isolated to the production worker"):
            self.plan()
        self.api["Config"]["Env"].pop()
        beat[:] = [
            value for value in beat if not value.startswith("HOOKSTRIDE_GO_FLEET_TARGET_ID=")
        ]
        beat.append("HOOKSTRIDE_GO_FLEET_TARGET_ID=aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        with self.assertRaisesRegex(ValueError, "pins differ"):
            self.plan()

    def test_runtime_preflight_requires_publisher_marker_on_worker_and_beat(self):
        private, old_revision = self.runtime_fixture()
        for role in ("worker", "beat"):
            env = self.services[role]["Config"]["Env"]
            env[:] = [value for value in env if not value.startswith(
                "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN=",
            )]
        with self.assertRaisesRegex(ValueError, "Runtime rollout requires"):
            build_plan(self.receipt, self.api, self.image, self.services, self.networks,
                       private_network=private, old_revision=old_revision)

    def test_runtime_preflight_preserves_worker_isolation_and_configured_private_access(self):
        private, old_revision = self.runtime_fixture()
        result = build_plan(self.receipt, self.api, self.image, self.services, self.networks,
                            private_network=private, old_revision=old_revision)
        self.assertEqual(set(result["services"]["worker"]["networks"]),
                         {EGRESS, BACKEND, private})
        self.assertNotIn(private, result["services"]["beat"]["networks"])
        self.networks[private]["Internal"] = False
        with self.assertRaises(ValueError):
            build_plan(self.receipt, self.api, self.image, self.services, self.networks,
                       private_network=private, old_revision=old_revision)

    def test_runtime_preflight_refuses_uncommissioned_private_connectivity(self):
        private, old_revision = self.runtime_fixture()
        del self.services["worker"]["NetworkSettings"]["Networks"][private]
        with self.assertRaises(ValueError):
            build_plan(self.receipt, self.api, self.image, self.services, self.networks,
                       private_network=private, old_revision=old_revision)

    def test_runtime_preflight_refuses_gateway_ingress_attachment(self):
        private, old_revision = self.runtime_fixture()
        self.services["database-gateway"]["NetworkSettings"]["Networks"][private] = {}
        with self.assertRaises(ValueError):
            build_plan(self.receipt, self.api, self.image, self.services, self.networks,
                       private_network=private, old_revision=old_revision)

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
