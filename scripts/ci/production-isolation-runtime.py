#!/usr/bin/env python3
"""Owned Docker rehearsal: verified TLS DB routing, broker/tasks and egress isolation.

Creates only synthetic data and uniquely named containers/networks. The caller
must select its intended Docker daemon; CI invokes this inside its disposable
rootless daemon. No host firewall, production resources or customer DSN is used.
"""

import argparse
import json
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def docker(*args, check=True, stdin=None):
    return subprocess.run(
        ["docker", *map(str, args)],
        capture_output=True,
        text=True,
        check=check,
        input=stdin,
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
    parser.add_argument("--ops-image")
    args = parser.parse_args()
    project = "hookstride-isolation-lab-" + uuid.uuid4().hex[:10]
    names = {key: project + "-" + key for key in ("uplink", "backend", "egress", "shared")}
    containers, networks = [], []
    summary = {}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hookstride-db-gateway-") as folder:
        folder = Path(folder)
        try:
            for key in ("uplink", "backend", "egress", "shared"):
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
                recovery_tmpfs=False,
                tls_ca=False,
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
                if recovery_tmpfs:
                    flags += [
                        "--tmpfs",
                        "/run/recovery:rw,noexec,nosuid,mode=0700,uid=10001,gid=10001,size=256m",
                    ]
                if ca_path:
                    flags += [
                        "--mount",
                        "type=bind,src=/etc/ssl/certs/ca-certificates.crt,"
                        "dst=" + ca_path + ",readonly",
                    ]
                if tls_ca:
                    flags += ["--mount", "type=bind,src=" + str(folder / "server.crt")
                              + ",dst=/tmp/gateway-lab-ca.crt,readonly"]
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
                "redis", "redis:7-alpine", ["redis-server"],
                network="backend", alias="hookstride-production-redis",
            )
            docker("start", redis)
            docker("network", "connect", "--alias", "hookstride-production-redis",
                   names["uplink"], redis)
            other_redis = create(
                "shared-redis", "redis:7-alpine",
                ["redis-server", "--requirepass", "synthetic-shared-network-password"],
                network="shared", alias="redis",
            )
            docker("start", other_redis)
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
                "CELERY_BROKER_URL": "redis://hookstride-production-redis:6379/0",
                "CELERY_RESULT_BACKEND": "redis://hookstride-production-redis:6379/1",
                "CACHE_URL": "redis://hookstride-production-redis:6379/2",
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

            # A real dump/restore checks the operator's read-only migration
            # verifier, using only synthetic data and a second owned database.
            docker("exec", db, "createdb", "-p", "55432", "-U", "gateway_lab", "migration_target")
            migration_env = {
                key: value
                for key, value in env.items()
                if key
                not in {
                    "POSTGRES_CONNECT_HOSTADDR",
                    "POSTGRES_CONNECT_PORT",
                    "HOOKSTRIDE_WORKER_ISOLATION",
                }
            }
            migration_env.update(
                {
                    "HOOKSTRIDE_SOURCE_DATABASE_URL": dsn,
                    "HOOKSTRIDE_TARGET_DATABASE_URL": dsn.replace(
                        "/gateway_lab?", "/migration_target?"
                    ),
                }
            )
            migration = create(
                "migration-check",
                args.ops_image or args.image,
                ["sleep", "600"],
                network="uplink",
                env=migration_env,
                recovery_tmpfs=True,
            )
            docker("cp", folder / "server.crt", migration + ":/tmp/gateway-lab-ca.crt")
            docker("start", migration)
            # Invoke the exact Go-forward TLS gate with the real psycopg 3
            # runtime, not a fabricated ConnectionInfo or SSL flag.
            tls_guard = """
import os
import psycopg
from django.db import connection, transaction
from apps.controlplane.management.commands.production_expand_go_schema import (
    require_verified_postgres_tls,
)
connection.ensure_connection()
with transaction.atomic(), connection.cursor() as cursor:
    cursor.execute("SET TRANSACTION READ ONLY")
    require_verified_postgres_tls(connection.connection, cursor)
with psycopg.connect(os.environ["DATABASE_URL"], sslmode="require") as raw:
    with raw.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()")
        assert cursor.fetchone() == (True,)
        try:
            require_verified_postgres_tls(raw, cursor)
        except ValueError:
            pass
        else:
            raise AssertionError("Non-verify-full TLS was accepted")
print("PASS actual psycopg3 verified TLS Go forward guard")
"""
            tls_proof = docker("exec", migration, "python", "manage.py", "shell", "-c", tls_guard)
            assert "PASS actual psycopg3 verified TLS Go forward guard" in tls_proof.stdout
            print("PASS actual psycopg3 verified TLS Go forward guard")
            fixture = (
                "from datetime import date; "
                "from apps.webhooks.models import Account,Project,Endpoint,Event,UsageMonthly; "
                "a=Account.objects.create(name='Migration fixture',slug='migration-fixture'); "
                "p=Project.objects.create(account=a,name='Migration fixture',slug='migration'); "
                "e=Endpoint.objects.create(project=p,name='Fixture',"
                "url='https://example.com/fixture'); "
                "Event.objects.create(endpoint=e,event_type='synthetic.fixture',"
                "payload={'synthetic':True},status='delivered'); "
                "UsageMonthly.objects.create(project=p,period_start=date(2026,1,1),events_ingested=7)"
            )
            docker("exec", migration, "python", "manage.py", "shell", "-c", fixture)
            check_command = ["python", "scripts/ops/database_migration_check.py"]
            docker("exec", migration, *check_command, "preflight")
            docker(
                "exec",
                db,
                "pg_dump",
                "-p",
                "55432",
                "-U",
                "gateway_lab",
                "--format=custom",
                "--schema=public",
                "--no-owner",
                "--no-acl",
                "--file=/tmp/migration-fixture.dump",
                "gateway_lab",
            )
            catalog = docker(
                "exec", db, "pg_restore", "--list", "/tmp/migration-fixture.dump"
            ).stdout
            selected = (
                "\n".join(
                    line
                    for line in catalog.splitlines()
                    if not re.match(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public\s+", line)
                )
                + "\n"
            )
            docker(
                "exec", "-i", db, "sh", "-c", "cat > /tmp/migration-fixture.list", stdin=selected
            )
            restored = docker(
                "exec",
                db,
                "pg_restore",
                "-p",
                "55432",
                "-U",
                "gateway_lab",
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-acl",
                "--use-list=/tmp/migration-fixture.list",
                "--dbname=migration_target",
                "/tmp/migration-fixture.dump",
                check=False,
            )
            assert restored.returncode == 0, restored.stderr
            compared = docker("exec", migration, *check_command, "compare", check=False)
            if compared.returncode != 0:
                # Only these disposable synthetic databases may print schema definitions.
                # Never expose catalog or customer data in the real operator verifier.
                diagnostic = (
                    "from scripts.ops.database_migration_check import "
                    "database, public_objects, columns, integrity_definitions; "
                    "exec(\"with database('HOOKSTRIDE_SOURCE_DATABASE_URL') as source, "
                    "database('HOOKSTRIDE_TARGET_DATABASE_URL') as target:\\n"
                    " for label, fn in [('objects', public_objects), ('columns', columns), "
                    "('integrity', integrity_definitions)]:\\n"
                    "  before, after = fn(source), fn(target)\\n"
                    "  if label == 'integrity':\\n"
                    "   before = [row for group in before for row in group]\\n"
                    "   after = [row for group in after for row in group]\\n"
                    "  if before != after:\\n"
                    "   print(label, 'source only:', sorted(set(before)-set(after), key=repr))\\n"
                    "   print(label, 'target only:', sorted(set(after)-set(before), key=repr))\\n"
                    "   if set(before)==set(after): print('Ordering differs')\")"
                )
                details = docker(
                    "exec", migration, "python", "-c", diagnostic, check=False,
                )
                print(details.stdout, details.stderr)
            assert compared.returncode == 0, compared.stderr
            result = json.loads(compared.stdout)
            assert result["encrypted_destinations"] == 1 and result["receiver_hmac_keys_match"]
            assert (
                docker("exec", migration, *check_command, "preflight", check=False).returncode != 0
            )
            wrong_key = docker(
                "exec",
                "--env",
                'WEBHOOK_SIGNING_KEYS={"k1":"enp6enp6enp6enp6enp6enp6enp6enp6enp6enp6eno="}',
                migration,
                *check_command,
                "compare",
                check=False,
            )
            assert wrong_key.returncode != 0

            def target_sql(statement):
                return docker(
                    "exec",
                    db,
                    "psql",
                    "-p",
                    "55432",
                    "-U",
                    "gateway_lab",
                    "-d",
                    "migration_target",
                    "--set=ON_ERROR_STOP=1",
                    "-c",
                    statement,
                )

            # Prove that the verifier still rejects a changed allowlist on the
            # real restored PostgreSQL schema, then restore the exact policy.
            target_sql(
                "ALTER TABLE public.alerts_projectalertchannel "
                "DROP CONSTRAINT alert_channel_kind_valid, "
                "ADD CONSTRAINT alert_channel_kind_valid CHECK (kind IN "
                "('email','webhook','slack','discord','teams','pagerduty','extra'))"
            )
            assert docker("exec", migration, *check_command, "compare", check=False).returncode != 0
            target_sql(
                "ALTER TABLE public.alerts_projectalertchannel "
                "DROP CONSTRAINT alert_channel_kind_valid, "
                "ADD CONSTRAINT alert_channel_kind_valid CHECK (kind IN "
                "('email','webhook','slack','discord','teams','pagerduty'))"
            )
            assert docker("exec", migration, *check_command, "compare").returncode == 0
            target_sql("UPDATE public.webhooks_usagemonthly SET events_ingested=8")
            assert docker("exec", migration, *check_command, "compare", check=False).returncode != 0
            target_sql("UPDATE public.webhooks_usagemonthly SET events_ingested=7")
            assert docker("exec", migration, *check_command, "compare").returncode == 0
            target_sql("SELECT setval('public.django_migrations_id_seq',999999,true)")
            assert docker("exec", migration, *check_command, "compare", check=False).returncode != 0
            # The context manager enforces read-only SQL at the server, not just
            # a convention in the verifier's Python code.
            readonly = (
                "from scripts.ops.database_migration_check import database; "
                "exec(\"with database('HOOKSTRIDE_SOURCE_DATABASE_URL') as c:\\n"
                " c.execute('CREATE TABLE public.must_not_exist(id int)')\")"
            )
            assert docker("exec", migration, "python", "-c", readonly, check=False).returncode != 0
            summary["real_dump_restore_preserves_encrypted_keys_and_migration_guards"] = True
            if args.ops_image:
                docker("exec", db, "createdb", "-p", "55432", "-U", "gateway_lab", "archive_target")
                target = dsn.replace("/gateway_lab?", "/archive_target?")
                target_env = ["--env", "HOOKSTRIDE_TARGET_DATABASE_URL=" + target]
                docker("exec", migration, "age-keygen", "--output", "/tmp/fixture-age.key")
                docker("exec", migration, "age-keygen", "--output", "/tmp/wrong-age.key")
                recipient = docker(
                    "exec", migration, "age-keygen", "-y", "/tmp/fixture-age.key"
                ).stdout.strip()
                docker(
                    "cp",
                    ROOT / "deploy/database/configure_private_env.sh",
                    migration + ":/tmp/private-config.sh",
                )
                configuration = [
                    "exec",
                    "--user",
                    "0",
                    "-i",
                    migration,
                    "bash",
                    "-x",
                    "/tmp/private-config.sh",
                    "migration",
                ]
                private_inputs = [dsn, recipient, target, env["WEBHOOK_SIGNING_KEYS"], "k1"]
                invalid = [*private_inputs[:3], "invalid-private-json", "k1"]
                refused = docker(*configuration, stdin="\n".join(invalid) + "\n", check=False)
                assert refused.returncode != 0
                docker(
                    "exec",
                    "--user",
                    "0",
                    migration,
                    "sh",
                    "-c",
                    "test ! -e /root/.config/hookstride/database-migration.env",
                )
                configured = docker(
                    *configuration, stdin="\n".join(private_inputs) + "\n", check=False
                )
                assert configured.returncode == 0, configured.stderr
                for value in (dsn, target, env["WEBHOOK_SIGNING_KEYS"], "invalid-private-json"):
                    assert (
                        value
                        not in configured.stdout
                        + configured.stderr
                        + refused.stdout
                        + refused.stderr
                    )
                protected = (
                    "from pathlib import Path; "
                    "p=Path('/root/.config/hookstride/database-migration.env'); "
                    "assert p.stat().st_mode & 0o777 == 0o600; "
                    "assert b'WEBHOOK_SIGNING_KEYS=' in p.read_bytes()"
                )
                docker("exec", "--user", "0", migration, "python", "-c", protected)
                assert (
                    docker(
                        *configuration, stdin="\n".join(private_inputs) + "\n", check=False
                    ).returncode
                    != 0
                )
                summary["private_configuration_hidden_validated_and_not_overwritten"] = True
                archive_command = ["python", "scripts/ops/database_archive.py"]
                docker(
                    "exec",
                    "--env",
                    "HOOKSTRIDE_BACKUP_AGE_RECIPIENT=" + recipient,
                    migration,
                    *archive_command,
                    "create",
                    "/tmp/fixture.dump.age",
                )
                identity_env = ["--env", "HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE=/tmp/fixture-age.key"]
                failed = docker(
                    "exec",
                    *target_env,
                    "--env",
                    "HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE=/tmp/wrong-age.key",
                    migration,
                    *archive_command,
                    "restore",
                    "/tmp/fixture.dump.age",
                    check=False,
                )
                assert failed.returncode != 0
                docker("exec", *target_env, migration, *check_command, "preflight")
                corrupt = (
                    "from pathlib import Path; p=Path('/tmp/fixture.dump.age'); "
                    "data=bytearray(p.read_bytes()); data[-3]^=1; "
                    "Path('/tmp/corrupt.dump.age').write_bytes(data)"
                )
                docker("exec", migration, "python", "-c", corrupt)
                failed = docker(
                    "exec",
                    *target_env,
                    *identity_env,
                    migration,
                    *archive_command,
                    "restore",
                    "/tmp/corrupt.dump.age",
                    check=False,
                )
                assert failed.returncode != 0
                docker("exec", *target_env, migration, *check_command, "preflight")
                restored = docker(
                    "exec",
                    *target_env,
                    *identity_env,
                    migration,
                    *archive_command,
                    "restore",
                    "/tmp/fixture.dump.age",
                    check=False,
                )
                assert restored.returncode == 0, restored.stderr
                docker("exec", *target_env, migration, *check_command, "compare")
                occupied = docker(
                    "exec",
                    *target_env,
                    *identity_env,
                    migration,
                    *archive_command,
                    "restore",
                    "/tmp/fixture.dump.age",
                    check=False,
                )
                assert occupied.returncode != 0
                docker("exec", *target_env, migration, *check_command, "compare")
                summary["age_authenticated_restore_private_tmpfs_and_failure_guards"] = True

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
                tls_ca=True,
            )
            docker("network", "connect", names["backend"], worker)
            docker("network", "connect", names["uplink"], worker)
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
            api_env["WEBHOOK_INDEPENDENT_RECOVERY"] = "1"
            api = create("api-check", args.image, ["sleep", "900"], network="uplink", env=api_env)
            docker("network", "connect", names["shared"], api)
            docker("cp", folder / "server.crt", api + ":/tmp/gateway-lab-ca.crt")
            docker("start", api)
            redis_probe = (
                "import os,redis\n"
                "from redis.exceptions import AuthenticationError\n"
                "for name in ('CELERY_BROKER_URL','CELERY_RESULT_BACKEND','CACHE_URL'):\n"
                "    assert redis.Redis.from_url(os.environ[name], "
                "socket_connect_timeout=3,socket_timeout=3).ping()\n"
                "client=redis.Redis(host='redis',socket_connect_timeout=3,socket_timeout=3)\n"
                "try:\n"
                "    client.ping()\n"
                "except AuthenticationError:\n"
                "    pass\n"
                "else:\n"
                "    raise AssertionError('Expected shared Redis auth failure')\n"
            )
            docker("exec", api, "python", "-c", redis_probe)
            summary["private_redis_alias_avoids_shared_dns_collision"] = True

            # Exercise the new standalone process in idle database mode without
            # Beat. A stale row with a durable 2xx must be finalized without a send.
            interrupted = (
                "from apps.webhooks.models import DeliveryAttempt, Endpoint, Event; "
                "e=Event.objects.create(endpoint=Endpoint.objects.get(), "
                "event_type='synthetic.recovery',payload={},status='delivering'); "
                "DeliveryAttempt.objects.create(event=e,attempt_number=1,status_code=204)"
            )
            docker("exec", api, "python", "manage.py", "shell", "-c", interrupted)
            recovery = create(
                "delivery-recovery",
                args.image,
                ["python", "manage.py", "run_delivery_recovery"],
                network="uplink",
                env={**api_env, "WEBHOOK_DATABASE_IDLE_MODE": "1"},
                restart=True,
                tls_ca=True,
            )
            docker("start", recovery)
            repaired = (
                "from apps.webhooks.models import Event; "
                "e=Event.objects.get(event_type='synthetic.recovery'); "
                "assert e.status=='delivered' and e.attempts.count()==e.attempt_count==1"
            )
            wait_for(
                lambda: docker(
                    "exec", api, "python", "manage.py", "shell", "-c", repaired, check=False
                ).returncode == 0,
                "independent recovery in idle mode without Beat",
                seconds=25,
            )
            summary["independent_recovery_finalizes_persisted_receipt_without_resend"] = True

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
            # Real PostgreSQL through each network route, with the deployed
            # Redis cache shared between repeated SQL-health calls. The process
            # heartbeat keeps running while idle SQL results are reused.
            idle_code = (
                "from django.test import override_settings; "
                "from django.test.utils import CaptureQueriesContext; "
                "from django.db import connection; "
                "from django.core.cache import cache; "
                "from config.database_health import database_health; "
                "cache.clear(); "
                "profile=override_settings(WEBHOOK_DATABASE_IDLE_MODE=True); profile.enable(); "
                "scope='idle-runtime'; "
                "queries=CaptureQueriesContext(connection); queries.__enter__(); "
                "samples=[database_health(scope) for _ in range(20)]; "
                "queries.__exit__(None,None,None); "
                "assert len(queries)==1, len(queries); "
                "assert all(s['ok'] for s in samples); "
                "assert len({s['checked_at'] for s in samples})==1; "
                "print('PASS: repeated idle health probes execute one SQL query')"
            )
            for container in (api, worker):
                docker("exec", container, "python", "manage.py", "shell", "-c", idle_code)
            docker(
                "exec", "-e", "WEBHOOK_DATABASE_IDLE_MODE=1", gateway,
                "python", "deploy/egress/database_gateway.py", "--health-check",
            )
            summary["idle_health_samples_shared_on_both_real_database_routes"] = True
            bad = (
                "import psycopg,os; "
                "psycopg.connect(os.environ['DATABASE_URL'],host='wrong-host.example.test',"
                "hostaddr='10.240.242.4',port=5432,connect_timeout=5)"
            )
            failed = docker("exec", worker, "python", "-c", bad, check=False)
            assert failed.returncode != 0 and "certificate" in failed.stderr.lower()
            summary["wrong_tls_hostname_rejected"] = True
            from full_stack_rollout_lab import rehearse

            beat = create(
                "beat", args.image,
                ["celery", "-A", "config", "beat", "-l", "warning", "--schedule",
                 "/tmp/webhook-celerybeat-schedule"],
                network="uplink", env=api_env, restart=True, tls_ca=True,
            )
            docker("start", beat)
            rehearse(project, args.image, folder, api, gateway,
                     {"worker": worker, "delivery-recovery": recovery, "beat": beat})
            summary["full_stack_worker_scheduler_replacement_and_interrupted_rollback"] = True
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
