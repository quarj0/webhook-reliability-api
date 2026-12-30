#!/usr/bin/env python3
"""Profile disposable PostgreSQL databases. Results never satisfy the hosted gate."""

import argparse
import json
import os
import pathlib
import subprocess
import time


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


RESOURCE_SAMPLE = (
    "head -n 1 /proc/loadavg; head -n 1 /proc/stat; cat /sys/fs/cgroup/cpu.stat; "
    "cat /proc/pressure/io 2>/dev/null || true"
)


def trials(full):
    base = dict(Path="outbound", Clients=48, Writers=12, Tenants=2, History=True, Rate=0)
    cases = [
        ("outbound", {}),
        ("one-client-one-writer", dict(Clients=1, Writers=1)),
        ("one-writer", dict(Writers=1)),
        ("no-history", dict(History=False)),
        ("open-500", dict(Rate=500)),
        ("inbound", dict(Path="mixed", Clients=8, Tenants=1, History=False)),
        ("inbound-single", dict(Path="mixed", Clients=1, Writers=1, Tenants=1, History=False)),
    ]
    if full:
        cases += [(f"tenants-{n}", dict(Tenants=n)) for n in (1, 10, 50)]
        cases += [(f"clients-{n}", dict(Clients=n)) for n in (1, 8, 16, 32, 64, 128)]
        cases += [(f"writers-{n}", dict(Writers=n)) for n in (4, 8, 16, 24, 32)]
        cases += [(f"batch-{n}", dict(Batch=n)) for n in (1, 4, 8, 32)]
        cases += [(f"open-{n}", dict(Rate=n)) for n in (2000, 5000)]
        cases += [
            (p, dict(Path=p, Clients=8, Tenants=1, History=False)) for p in ("custom", "shopify")
        ]
    return [(name, base | changes) for name, changes in cases]


def environment():
    print("runner", os.getenv("RUNNER_NAME", "local"), "logical_cpus", os.cpu_count(), flush=True)
    # The runner service can inherit a tighter quota from its user slice.
    for line in pathlib.Path("/proc/self/cgroup").read_text().splitlines():
        if line.startswith("0::"):
            root = pathlib.Path("/sys/fs/cgroup")
            group = root / line[3:].lstrip("/")
            for parent in (group, *group.parents):
                if not parent.is_relative_to(root):
                    break
                for name in ("cpu.max", "memory.max", "io.max"):
                    setting = parent / name
                    if setting.is_file():
                        print(setting, setting.read_text().strip(), flush=True)
    for file in (
        "/proc/loadavg",
        "/proc/pressure/cpu",
        "/proc/pressure/io",
        "/proc/pressure/memory",
        "/sys/fs/cgroup/cpu.max",
        "/sys/fs/cgroup/cpu.stat",
        "/sys/fs/cgroup/memory.max",
        "/proc/stat",
    ):
        path = pathlib.Path(file)
        if path.exists():
            print(
                file,
                path.read_text().splitlines()[: 8 if file.endswith("cpu.stat") else 1],
                flush=True,
            )


def experiment(args, storage):
    command = ["docker", "run", "-d", "--network", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust"]
    if storage == "tmpfs":
        command.extend(["--tmpfs", "/var/lib/postgresql/data:rw,size=1g"])
    command.extend(
        [
            "postgres:17-alpine",
            "-c",
            "shared_preload_libraries=pg_stat_statements",
            "-c",
            "pg_stat_statements.track=all",
            "-c",
            "track_wal_io_timing=on",
            "-c",
            "track_io_timing=on",
        ]
    )
    container = run(*command, capture_output=True).stdout.strip()

    def docker(*cmd, **kwargs):
        return run("docker", "exec", container, *cmd, **kwargs)

    db = "hookstride_data_plane_test"

    def sql(statement):
        return docker(
            "psql",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            db,
            "-c",
            statement,
            capture_output=True,
        ).stdout.strip()

    try:
        for _ in range(60):
            if (
                subprocess.run(
                    ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-q"]
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        else:
            raise RuntimeError("disposable database did not become ready")
        run("docker", "cp", str(args.binary), f"{container}:/tmp/intake.test")
        docker(
            "sh",
            "-c",
            "cat /sys/fs/cgroup/cpu.max /sys/fs/cgroup/memory.max; df -T /var/lib/postgresql/data",
        )
        for sync in ("on", "off"):
            full = storage == "disk" and sync == "on"
            cases = trials(full)
            if not full:
                cases = [case for case in cases if case[0] in ("outbound", "inbound")]
            if args.profiles and not full:
                continue
            for name, case in cases:
                if args.only and name not in args.only:
                    continue
                label = f"{storage}-{sync}-{name}"
                print("DIAGNOSTIC", label, flush=True)
                docker("createdb", "-U", "postgres", db)
                try:
                    sql("CREATE EXTENSION pg_stat_statements")
                    sql("SELECT pg_stat_reset_shared('wal'), pg_stat_statements_reset()")
                    if full and name in ("outbound", "inbound"):
                        print(
                            "postgres name|setting|unit",
                            sql(
                                "SELECT name,setting,unit FROM pg_settings WHERE name IN ("
                                "'max_connections','shared_buffers','wal_sync_method',"
                                "'checkpoint_timeout','max_wal_size','synchronous_commit','fsync',"
                                "'full_page_writes','effective_io_concurrency',"
                                "'track_io_timing') ORDER BY name"
                            ),
                            flush=True,
                        )
                        docker(
                            "sh",
                            "-c",
                            RESOURCE_SAMPLE,
                        )
                    case["Seconds"] = args.seconds
                    options = [
                        "-test.run",
                        "^TestIntakeDiagnostics$",
                        "-test.v",
                        "-test.timeout=4m",
                    ]
                    if args.profiles and full and name in ("inbound", "outbound"):
                        # Profile independently so instrumentation does not bias comparison trials.
                        options.extend(
                            [
                                "-test.cpuprofile=/tmp/cpu",
                                "-test.memprofile=/tmp/heap",
                                "-test.mutexprofile=/tmp/mutex",
                                "-test.blockprofile=/tmp/block",
                                "-test.trace=/tmp/trace",
                            ]
                        )
                    dsn = f"postgresql://postgres@127.0.0.1/{db}?sslmode=disable"
                    dsn += f"&synchronous_commit={sync}"
                    result = subprocess.run(
                        [
                            "docker",
                            "exec",
                            "-e",
                            f"HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL={dsn}",
                            "-e",
                            "HOOKSTRIDE_INTAKE_DIAGNOSTIC=" + json.dumps(case),
                            container,
                            "/tmp/intake.test",
                            *options,
                        ],
                        text=True,
                        capture_output=True,
                    )
                    print(result.stdout, result.stderr, flush=True)
                    result.check_returncode()
                    if full and name in ("outbound", "inbound"):
                        docker(
                            "sh",
                            "-c",
                            RESOURCE_SAMPLE,
                        )
                    print(
                        "wal records|bytes|syncs|sync_ms|writes|write_ms",
                        sql(
                            "SELECT wal_records,wal_bytes,wal_sync,wal_sync_time,"
                            "wal_write,wal_write_time FROM pg_stat_wal"
                        ),
                        flush=True,
                    )
                    print(
                        "statements calls|mean_exec_ms|total_exec_ms|wal_bytes|query",
                        sql(
                            "SELECT calls,round(mean_exec_time::numeric,3),"
                            "round(total_exec_time::numeric,1),wal_bytes,"
                            "left(regexp_replace(query,'[[:space:]]+',' ','g'),95) "
                            "FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 8"
                        ),
                        flush=True,
                    )
                    if name == "outbound" and full:
                        plan = (
                            pathlib.Path(__file__).resolve().parents[2] / "dataplane/event_list.sql"
                        )
                        statement = (
                            "ANALYZE; SELECT encode(digest,'hex') AS key "
                            "FROM hookstride_data.api_keys LIMIT 1 \\gset\n"
                            "PREPARE history AS " + plan.read_text() + "\n"
                            "EXPLAIN (ANALYZE, BUFFERS, WAL) EXECUTE history("
                            "decode(:'key','hex'),'pending','','','','','','0',NULL,NULL,25,0,false,'');"
                        )
                        print(
                            run(
                                "docker",
                                "exec",
                                "-i",
                                container,
                                "psql",
                                "-XAt",
                                "-v",
                                "ON_ERROR_STOP=1",
                                "-U",
                                "postgres",
                                "-d",
                                db,
                                input=statement,
                                capture_output=True,
                            ).stdout,
                            flush=True,
                        )
                    if args.profiles and full and name in ("inbound", "outbound"):
                        args.profiles.mkdir(parents=True, exist_ok=True)
                        for profile in ("cpu", "heap", "mutex", "block", "trace"):
                            run(
                                "docker",
                                "cp",
                                f"{container}:/tmp/{profile}",
                                str(args.profiles / f"{label}.{profile}"),
                            )
                finally:
                    docker("dropdb", "-U", "postgres", db)
    finally:
        run("docker", "rm", "-fv", container)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=pathlib.Path)
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--profiles", type=pathlib.Path)
    args = parser.parse_args()
    environment()
    for storage in ("disk", "tmpfs"):
        experiment(args, storage)
    environment()
