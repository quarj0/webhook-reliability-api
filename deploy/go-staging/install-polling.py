"""One-time install for the stock Coolify staging stacks. Run on the Docker host."""
import argparse
import getpass
import json
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID

HERE = Path(__file__).resolve().parent
DB = "hookstride_go_staging"
OWNER = "hookstride_go"
BRIDGE = "hookstride-staging-polling-db"
PUBLISHER = "hookstride_go_fleet_publisher"


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def run(*args, data="", optional=False):
    result = subprocess.run(args, input=data, text=True, capture_output=True, timeout=100)
    if result.returncode:
        if optional:
            return ""
        # Neither psql diagnostics nor Docker arguments may leak secrets.
        raise SystemExit(f"{args[0]} {args[1]} failed. Check the last installation step.")
    return result.stdout.strip()


def inspect(name, service):
    record = json.loads(run("docker", "inspect", name))[0]
    require(record["Config"]["Labels"].get("com.docker.compose.service") == service,
            f"Expected the {service} service.")
    require(record["State"]["Running"] and
            record["State"].get("Health", {}).get("Status", "healthy") == "healthy",
            f"Wait for {service} to be healthy.")
    return record


def env(record, key):
    return dict(x.split("=", 1) for x in record["Config"]["Env"]).get(key, "")


def volume(record):
    mounts = [m for m in record["Mounts"] if m["Destination"] == "/run/polling"
              and m["Type"] == "volume" and not m["RW"]]
    require(len(mounts) == 1, "Redeploy both staging stacks with the polling mounts first.")
    return mounts[0]["Name"]


def control_network(db, go, sync):
    # Coolify may attach a proxy network to all three services as well.
    services = (db, go, sync)
    common = set.intersection(*(set(r["NetworkSettings"]["Networks"]) for r in services))
    candidates = []
    for name in sorted(common):
        network = json.loads(run("docker", "network", "inspect", name))[0]
        if not network["Internal"] or network["Driver"] != "bridge":
            continue
        if not all(r["Id"] in network["Containers"] for r in services):
            continue
        label = (network.get("Labels") or {}).get("com.docker.compose.network", "")
        if not label or label == "control-db" or label.endswith(("-control-db", "_control-db")):
            candidates.append(name)
    require(len(candidates) == 1,
            "Expected one private control-db bridge shared by Postgres, go-api and config-sync. "
            f"Found {len(candidates)} matching bridges among {len(common)} shared networks.")
    return candidates[0]


def install(args):
    db = inspect(args.postgres, "postgres")
    go = inspect(args.go, "go-api")
    sync = inspect(args.sync, "config-sync")
    api = inspect(args.django, "api")
    target = str(UUID(env(go, "HOOKSTRIDE_GO_FLEET_TARGET_ID")))
    require(UUID(target).int and env(sync, "HOOKSTRIDE_GO_FLEET_TARGET_ID") == target
            and env(api, "HOOKSTRIDE_GO_FLEET_TARGET_ID") in ("", target),
            "Fleet target mismatch.")
    require(env(sync, "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN") == PUBLISHER,
            "Fleet must already have the restricted staging publisher.")
    require(not env(api, "HOOKSTRIDE_GO_POLLING_CONTROL_DATABASE_URL")
            and not env(sync, "HOOKSTRIDE_GO_STAGING_POLLING_PUBLISHER_DSN"),
            "Existing external polling logins detected. Do not mix provisioning methods.")
    network = json.loads(run("docker", "network", "inspect", BRIDGE))[0]
    require(network["Internal"] and set(network["Containers"]) == {db["Id"], api["Id"]},
            "Expected a private polling network shared only by Django and staging Postgres.")
    control_net = control_network(db, go, sync)
    volumes = {k: volume(v) for k, v in [
        ("runtime", go), ("control", api), ("publisher", sync),
    ]}
    require(len(set(volumes.values())) == 3, "Separate secret volumes required.")
    postgres = ["docker", "exec", "-i", "-u", "postgres", db["Id"]]

    def sql(statement):
        return run(*postgres, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", OWNER, "-d", DB,
                   data=statement)

    require(sql("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
            == target, "Database target mismatch.")
    require(sql("SELECT current_user=pg_get_userbyid(nspowner) FROM pg_namespace "
                "WHERE nspname='hookstride_data'") == "t", "Schema owner mismatch.")
    tls = sql("SHOW ssl")
    if tls == "on":
        require(sql("SHOW ssl_cert_file") == "polling-server.crt",
                "Custom TLS present. Preserve existing certificates and use manual setup.")
    else:
        require(tls == "off", "Unknown Postgres TLS state.")
    print(f"Verified staging target {target}. TLS is {tls}.")
    if not args.apply:
        print("Preflight only. Run with --apply to install.")
        return
    image = db["Image"]

    def helper(kind, script, data="", optional=False):
        return run("docker", "run", "--rm", "-i", "--network=none", "--entrypoint=sh",
                   "-v", volumes[kind] + ":/out", image, "-ec", script,
                   data=data, optional=optional)

    def write(kind, filename, content):
        uid = 65532 if kind == "runtime" else 10001
        helper(kind, f"umask 077; cd /out; f=$(mktemp); cat >$f; chown {uid}:{uid} $f; "
                     f"chmod 400 $f; mv -f $f {filename}", content)

    passwords = {}
    for kind in volumes:
        role = PUBLISHER if kind == "publisher" else "hookstride_go_polling_" + kind
        state = sql(f"SELECT rolpassword IS NOT NULL FROM pg_authid WHERE rolname='{role}'")
        require(kind != "publisher" or state, "Missing staging fleet publisher.")
        saved = helper(kind, f"cat /out/{kind}.url", optional=True)
        if not saved:
            saved = helper(kind, f"cat /out/{kind}.pending", optional=True)
        if state == "t":
            old = saved or (env(sync, "HOOKSTRIDE_GO_STAGING_REPLAY_PUBLISHER_DSN")
                            if kind == "publisher" else "")
            parsed = urlsplit(old)
            password = (unquote(parsed.password) if parsed.username == role and parsed.password
                        else getpass.getpass(f"Existing {role} password (hidden): "))
            require(password, "Existing passwords will not be reset.")
        else:
            password = secrets.token_hex(32)
            require(not state or kind == "publisher", "Existing passwordless role needs review.")
        passwords[kind] = (role, password, state)

    if tls == "off":
        print("Installing staging database TLS and reloading Postgres.")
        with tempfile.TemporaryDirectory() as temp:
            key, crt = (Path(temp) / name for name in ("server.key", "server.crt"))
            run("openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "365",
                "-subj", "/CN=hookstride-polling-postgres",
                "-addext", "subjectAltName=DNS:postgres,DNS:hookstride-polling-postgres",
                "-keyout", str(key), "-out", str(crt))
            for path in (key, crt):
                run(*postgres, "sh", "-ec", 'cd "$PGDATA"; umask 077; cat >polling-' + path.name,
                    data=path.read_text())
        sql("ALTER SYSTEM SET ssl_cert_file='polling-server.crt';\n"
            "ALTER SYSTEM SET ssl_key_file='polling-server.key';\n"
            "ALTER SYSTEM SET ssl='on';\nSELECT pg_reload_conf();")
        time.sleep(2)
        require(sql("SHOW ssl") == "on", "Postgres TLS reload failed.")
    ca = run(*postgres, "sh", "-ec", 'cat "$PGDATA/polling-server.crt"')
    pending = {}
    for kind, (role, password, state) in passwords.items():
        write(kind, "ca.pem", ca + "\n")
        host = "hookstride-polling-postgres" if kind == "control" else "postgres"
        url = (f"postgresql://{role}:{quote(password, safe='')}@{host}:5432/{DB}"
               "?sslmode=verify-full&sslrootcert=/run/polling/ca.pem")
        require(not any(c in password for c in "\r\n"), "Invalid password format.")
        pending[kind] = url
        if state != "t":
            # Credential-bearing loop values must never reach progress logs.
            print("Provisioning restricted polling login.")
            write(kind, kind + ".pending", url)
            create = "" if state else f"CREATE ROLE {role} LOGIN;\n"
            sql("BEGIN;\nSET LOCAL password_encryption='scram-sha-256';\n"
                + create + f"\\password {role}\n{password}\n{password}\nCOMMIT;")

    print("Installing scoped polling grants.")
    sql(run("bash", str(HERE / "render-polling-role-install.sh"), target))
    for kind, url in pending.items():
        fn = "lease_runtime" if kind == "runtime" else kind
        print("Verifying restricted polling login over TLS.")
        role, password, _ = passwords[kind]
        public_url = url.replace(f"{role}:{quote(password, safe='')}@", f"{role}@")
        result = run("docker", "run", "--rm", "-i", "--network",
                     BRIDGE if kind == "control" else control_net,
                     "-v", volumes[kind] + ":/run/polling:ro", "--entrypoint=sh", image,
                     "-ec", 'IFS= read -r PGPASSWORD; export PGPASSWORD; '
                     'read -r dsn; exec psql -XAtq "$dsn" -v ON_ERROR_STOP=1',
                     data=f"{password}\n{public_url}\n"
                          f"SELECT hookstride_data.polling_{fn}_ready('{target}');")
        require(result == "t", "Restricted polling login readiness failed.")
    write("runtime", "runtime.url", pending["runtime"])
    print("Checking transport guards and activating lease delivery.")
    sql(run("bash", str(HERE / "render-polling-transport-activate.sh"), target))
    write("control", "target", target)
    write("control", "control.url", pending["control"])
    write("publisher", "publisher.url", pending["publisher"])
    for kind in pending:
        helper(kind, f"rm -f /out/{kind}.pending")
    print("Installed. Verify the Go health header and project capability after fleet refresh.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    for key, service in (("postgres", "postgres"), ("go", "go-api"),
                         ("sync", "config-sync"), ("django", "api")):
        ids = run("docker", "ps", "-q", "--filter", f"label=com.docker.compose.service={service}",
                  "--filter", f"name=^/{service}-").splitlines()
        require(len(ids) == 1, f"Expected exactly one running staging {service} container.")
        setattr(options, key, ids[0])
    install(options)
