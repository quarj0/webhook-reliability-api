#!/usr/bin/env python3
"""Owned Docker rehearsal: verified TLS DB routing, broker/tasks and egress isolation.

Creates only synthetic data and uniquely named containers/networks. The caller
must select its intended Docker daemon; CI invokes this inside its disposable
rootless daemon. No host firewall, production resources or customer DSN is used.
"""

import argparse
import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def docker(*args, check=True):
    return subprocess.run(
        ["docker", *map(str, args)],
        capture_output=True,
        text=True,
        check=check,
        timeout=180,
    )


def wait_for(check, description, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.5)
    raise RuntimeError("Timed out: " + description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    project = "hookstride-isolation-lab-" + uuid.uuid4().hex[:10]
    names = {key: project + "-" + key for key in ("uplink", "backend", "egress")}
    containers, networks = [], []
    summary = {}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hookstride-db-gateway-") as folder:
        folder = Path(folder)
        try:
            for key in ("uplink", "backend", "egress"):
                flags = [] if key == "uplink" else ["--internal"]
                if key == "egress":
                    flags += ["--subnet", "10.240.242.0/29"]
                docker("network", "create", *flags, names[key])
                networks.append(names[key])
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "1",
                    "-keyout",
                    str(folder / "server.key"),
                    "-out",
                    str(folder / "server.crt"),
                    "-subj",
                    "/CN=db-external",
                    "-addext",
                    "subjectAltName=DNS:db-external",
                    "-addext",
                    "basicConstraints=critical,CA:TRUE",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            (folder / "server.crt").chmod(0o644)

            def create(
                service,
                image,
                command,
                *,
                network="egress",
                ip=None,
                env=None,
                alias=None,
                restart=False,
                ca_path=None,
            ):
                flags = [
                    "--name",
                    project + "-" + service,
                    "--label",
                    "com.docker.compose.project=" + project,
                    "--label",
                    "com.docker.compose.service=" + service,
                    "--network",
                    names[network],
                ]
                if ip:
                    flags += ["--ip", ip]
                if alias:
                    flags += ["--network-alias", alias]
                if restart:
                    flags += ["--restart", "unless-stopped"]
                if ca_path:
                    flags += [
                        "--mount",
                        "type=bind,src=/etc/ssl/certs/ca-certificates.crt,"
                        "dst=" + ca_path + ",readonly",
                    ]
                for key, value in (env or {}).items():
                    flags += ["--env", key + "=" + value]
                cid = docker("create", *flags, image, *command).stdout.strip()
                containers.append(cid)
                return cid

            # Discover Docker's provided proxy defaults without logging them.
            probe = create(
                "proxy-defaults",
                args.image,
                ["python", "-c", "import certifi; print(certifi.where())"],
                network="uplink",
            )
            raw = json.loads(docker("inspect", probe).stdout)[0]["Config"]["Env"]
            defaults = dict(value.split("=", 1) for value in raw if "=" in value)
            parent = urlsplit(defaults.get("HTTPS_PROXY") or defaults.get("https_proxy") or "")
            docker("start", probe)
            assert docker("wait", probe).stdout.strip() == "0"
            ca_path = docker("logs", probe).stdout.strip()
            assert ca_path.startswith("/app/.venv/") and ca_path.endswith("cacert.pem")
            squid = (ROOT / "deploy/egress/squid.production.conf").read_text()
            if parent.hostname:
                if parent.username or parent.password or parent.scheme != "http":
                    raise RuntimeError("Unsupported lab upstream proxy configuration")
                squid += (
                    f"\ncache_peer {parent.hostname} parent {parent.port or 80} 0 "
                    "no-query default\nnever_direct allow all\n"
                )
            (folder / "squid.conf").write_text(squid)

            db = create(
                "postgres",
                "postgres:17-alpine",
                [
                    "sh",
                    "-c",
                    "chown postgres:postgres /tmp/lab-server.key /tmp/lab-server.crt; "
                    "chmod 600 /tmp/lab-server.key; "
                    "exec docker-entrypoint.sh postgres -p 55432 -c ssl=on "
                    "-c ssl_cert_file=/tmp/lab-server.crt -c ssl_key_file=/tmp/lab-server.key",
                ],
                network="uplink",
                alias="db-external",
                env={
                    "POSTGRES_USER": "gateway_lab",
                    "POSTGRES_DB": "gateway_lab",
                    "POSTGRES_PASSWORD": "synthetic-lab-password-only",
                },
            )
            docker("cp", folder / "server.key", db + ":/tmp/lab-server.key")
            docker("cp", folder / "server.crt", db + ":/tmp/lab-server.crt")
            docker("start", db)
            wait_for(
                lambda: (
                    docker(
                        "exec", db, "pg_isready", "-p", "55432", "-U", "gateway_lab", check=False
                    ).returncode
                    == 0
                ),
                "PostgreSQL",
            )
            dsn = (
                "postgresql://gateway_lab:synthetic-lab-password-only@db-external:55432/"
                "gateway_lab?sslmode=verify-full&channel_binding=require"
                "&sslrootcert=/tmp/gateway-lab-ca.crt"
            )
            # The real production hook requires a healthy gateway status.
            gateway = docker(
                "create",
                "--name",
                project + "-database-gateway",
                "--label",
                "com.docker.compose.project=" + project,
                "--label",
                "com.docker.compose.service=database-gateway",
                "--network",
                names["egress"],
                "--ip",
                "10.240.242.4",
                "--env",
                "DATABASE_URL=" + dsn,
                "--health-cmd",
                "python deploy/egress/database_gateway.py --check",
                "--health-interval",
                "2s",
                "--health-timeout",
                "12s",
                "--health-retries",
                "5",
                args.image,
                "python",
                "deploy/egress/database_gateway.py",
            ).stdout.strip()
            containers.append(gateway)
            docker("network", "connect", names["uplink"], gateway)
            docker("cp", folder / "server.crt", gateway + ":/tmp/gateway-lab-ca.crt")
            docker("start", gateway)
            wait_for(
                lambda: (
                    json.loads(docker("inspect", gateway).stdout)[0]["State"]
                    .get("Health", {})
                    .get("Status")
                    == "healthy"
                ),
                "verified TLS through gateway",
            )
            summary["gateway_tls_verify_full_and_channel_binding"] = True

            redis = create(
                "redis", "redis:7-alpine", ["redis-server"], network="backend", alias="redis"
            )
            docker("start", redis)
            docker("network", "connect", "--alias", "redis", names["uplink"], redis)
            squid_id = create("egress-proxy", "ubuntu/squid:6.6-24.04_beta", [], ip="10.240.242.3")
            docker("network", "connect", names["uplink"], squid_id)
            docker("cp", folder / "squid.conf", squid_id + ":/etc/squid/squid.conf")
            docker("start", squid_id)
            wait_for(
                lambda: (
                    docker("exec", squid_id, "squid", "-k", "check", check=False).returncode == 0
                ),
                "Squid",
            )
            env = {
                "DJANGO_DEBUG": "0",
                "DJANGO_ALLOWED_HOSTS": "api.example.test",
                "DJANGO_SECRET_KEY": "synthetic-ci-only-secret-not-for-production-1234567890",
                "DATABASE_URL": dsn,
                "POSTGRES_CONNECT_HOSTADDR": "10.240.242.4",
                "POSTGRES_CONNECT_PORT": "5432",
                "POSTGRES_CONN_MAX_AGE": "0",
                "WEBHOOK_EGRESS_PROXY": "http://10.240.242.3:3128",
                "WEBHOOK_EGRESS_LEGACY_DESTINATIONS": "1",
                "HOOKSTRIDE_WORKER_ISOLATION": "production",
                "WEBHOOK_SIGNING_KEYS": '{"k1":"dGVzdC1vbmx5LW91dGJvdW5kLWtleS1tYXRlcmlhbCE="}',
                "WEBHOOK_SIGNING_ALLOW_PLAINTEXT": "0",
                "PYTHON_DOTENV_DISABLED": "1",
            }
            migrate = create(
                "migrate", args.image, ["python", "manage.py", "migrate", "--noinput"], env=env
            )
            docker("network", "connect", names["backend"], migrate)
            docker("cp", folder / "server.crt", migrate + ":/tmp/gateway-lab-ca.crt")
            docker("start", migrate)
            assert docker("wait", migrate).stdout.strip() == "0", (
                "Migration through private gateway failed"
            )
            summary["real_django_migrations_through_private_gateway"] = True

            worker = create(
                "worker",
                args.image,
                [
                    "python",
                    "deploy/egress/start_worker.py",
                    "celery",
                    "-A",
                    "config",
                    "worker",
                    "-P",
                    "gevent",
                    "-c",
                    "2",
                    "-l",
                    "warning",
                ],
                ip="10.240.242.2",
                env=env,
                restart=True,
                ca_path=ca_path,
            )
            docker("network", "connect", names["backend"], worker)
            docker("network", "connect", names["uplink"], worker)
            docker("cp", folder / "server.crt", worker + ":/tmp/gateway-lab-ca.crt")
            # httpx trust_env=False intentionally ignores SSL_CERT_FILE. The
            # test-only read-only certifi mount supplies session trust instead.
            docker("start", worker)
            wait_for(
                lambda: json.loads(docker("inspect", worker).stdout)[0]["State"]["Restarting"],
                "guard refusing externally routed worker",
                seconds=30,
            )
            summary["platform_added_uplink_refused_before_consumer_start"] = True

            hook = [
                "sh",
                str(ROOT / "deploy/egress/enforce_worker_isolation.sh"),
                project,
                "--repair",
                "--production",
            ]
            result = subprocess.run(hook, text=True, capture_output=True, timeout=120)
            print(result.stdout, end="")
            if result.returncode:
                print(result.stderr)
                raise RuntimeError("Production isolation deployment hook failed")
            summary["real_deployment_hook_restored_isolation"] = True

            code = (
                "from django.db import connection; "
                "from apps.webhooks.tasks import reconcile_delivery_queue; "
                "connection.ensure_connection(); assert connection.connection.pgconn.ssl_in_use; "
                "assert connection.settings_dict['HOST']=='db-external'; "
                "assert reconcile_delivery_queue.delay().get(timeout=30)==0; "
                "print('PASS: broker, worker and verified PostgreSQL through private gateway')"
            )
            docker("exec", worker, "python", "manage.py", "shell", "-c", code)
            summary["real_celery_database_task_through_private_gateway"] = True

            api_env = {
                key: value
                for key, value in env.items()
                if key
                not in {
                    "POSTGRES_CONNECT_HOSTADDR",
                    "POSTGRES_CONNECT_PORT",
                    "HOOKSTRIDE_WORKER_ISOLATION",
                }
            }
            api = create("api-check", args.image, ["sleep", "300"], network="uplink", env=api_env)
            docker("cp", folder / "server.crt", api + ":/tmp/gateway-lab-ca.crt")
            docker("start", api)

            def status(expected):
                code = (
                    "import json; "
                    "from django.test import RequestFactory; "
                    "from config.health import operational_status; "
                    "response=operational_status(RequestFactory().get('/status/')); "
                    f"assert response.status_code=={expected}, response.content; "
                    "checks=json.loads(response.content)['checks']; "
                    "assert checks['database'] and checks['cache']"
                )
                return (
                    docker(
                        "exec", api, "python", "manage.py", "shell", "-c", code, check=False
                    ).returncode
                    == 0
                )

            heartbeat = (
                "from apps.webhooks.tasks import record_worker_heartbeat; "
                "record_worker_heartbeat.delay()"
            )
            docker("exec", api, "python", "manage.py", "shell", "-c", heartbeat)
            wait_for(lambda: status(200), "healthy worker SQL heartbeat", seconds=30)
            docker("stop", gateway)
            docker("exec", api, "python", "manage.py", "shell", "-c", heartbeat)
            wait_for(lambda: status(503), "failed worker SQL path clears health", seconds=40)
            summary["gateway_failure_degrades_pipeline_while_api_db_stays_reachable"] = True

            docker("stop", worker)
            docker("network", "connect", names["uplink"], worker)
            docker("start", worker)
            wait_for(
                lambda: json.loads(docker("inspect", worker).stdout)[0]["State"]["Restarting"],
                "drifted worker refuses consumer startup",
                seconds=30,
            )
            refused = subprocess.run(hook, text=True, capture_output=True, timeout=30)
            assert refused.returncode != 0
            assert (
                names["uplink"]
                in json.loads(docker("inspect", worker).stdout)[0]["NetworkSettings"]["Networks"]
            )
            summary["unavailable_gateway_prevents_network_mutation"] = True

            docker("start", gateway)
            wait_for(
                lambda: (
                    json.loads(docker("inspect", gateway).stdout)[0]["State"]
                    .get("Health", {})
                    .get("Status")
                    == "healthy"
                ),
                "gateway recovery",
            )
            result = subprocess.run(hook, text=True, capture_output=True, timeout=120)
            if result.returncode:
                print(result.stdout, result.stderr)
                raise RuntimeError("Repeat production hook failed")
            docker("exec", api, "python", "manage.py", "shell", "-c", heartbeat)
            wait_for(lambda: status(200), "recovered worker SQL heartbeat", seconds=30)
            summary["gateway_restart_and_repeated_deployment_hook_recover"] = True
            bad = (
                "import psycopg,os; "
                "psycopg.connect(os.environ['DATABASE_URL'],host='wrong-host.example.test',"
                "hostaddr='10.240.242.4',port=5432,connect_timeout=5)"
            )
            failed = docker("exec", worker, "python", "-c", bad, check=False)
            assert failed.returncode != 0 and "certificate" in failed.stderr.lower()
            summary["wrong_tls_hostname_rejected"] = True
            print(
                json.dumps(
                    {
                        "completed": True,
                        "checks": summary,
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                    }
                )
            )
        finally:
            discovered = docker(
                "ps", "-aq", "--filter", "label=com.docker.compose.project=" + project, check=False
            ).stdout.split()
            for cid in dict.fromkeys([*reversed(containers), *discovered]):
                docker("rm", "-fv", cid, check=False)
            for name in reversed(networks):
                docker("network", "rm", name, check=False)


if __name__ == "__main__":
    main()
