"""Exact old/current retained gateway TCP forwarding against disposable TLS PostgreSQL."""
import asyncio
import hashlib
import importlib.util
import os
import pathlib
import sys
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(pathlib.Path("scripts/ops").resolve()))
from production_full_stack_go import same_direct_tls_database  # noqa: E402
from production_full_stack_host import PUBLISHER_SESSION_PROOF_SQL  # noqa: E402

EXPECTED_SESSION = ("legacy_gateway_reader", "legacy_gateway_reader",
                    False, False, False, False, False, False)


def load(path, name, expected):
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def restricted_queries(port, ca):
    args = dict(host="localhost", hostaddr="127.0.0.1", port=port,
                dbname="postgres", user="legacy_gateway_reader",
                password="disposable-gateway-reader", sslmode="verify-full",
                sslrootcert=str(ca), channel_binding="require", connect_timeout=3)
    with psycopg.connect(**args) as conn:
        assert conn.pgconn.ssl_in_use
        assert conn.execute(PUBLISHER_SESSION_PROOF_SQL).fetchone() == EXPECTED_SESSION
        ssl_row = conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()").fetchone()
        assert ssl_row == (True,)
        assert conn.execute("SELECT id FROM gateway_scope ORDER BY id").fetchall() == [(1,)]
        try:
            conn.execute("INSERT INTO gateway_scope VALUES (3, 'mine')")
        except psycopg.errors.InsufficientPrivilege:
            conn.rollback()
        else:
            raise AssertionError("fixture restricted role was able to write")
        # A second TCP session must not bypass the one-connection budget or
        # interrupt the existing established SCRAM-PLUS/TLS transaction.
        try:
            with psycopg.connect(**args):
                raise AssertionError("gateway admitted excess connection")
        except psycopg.OperationalError:
            pass
        assert conn.execute("SELECT id FROM gateway_scope").fetchall() == [(1,)]
    return args


def ambient_port_is_effective(args):
    # Real libpq defaults inherit PGPORT when the URI/kwargs omit the port.
    port = args["port"]
    with (
        patch.dict(os.environ, {"PGPORT": str(port)}),
        psycopg.connect(**{k: v for k, v in args.items() if k != "port"}) as conn,
    ):
        assert conn.pgconn.ssl_in_use
        assert conn.execute(PUBLISHER_SESSION_PROOF_SQL).fetchone() == EXPECTED_SESSION


def masquerade_is_not_publisher(args):
    with psycopg.connect(**{**args, "user": "legacy_gateway_masquerade",
                            "password": "disposable-gateway-masquerade",
                            "options": "-c role=legacy_gateway_reader"}) as conn:
        proof = conn.execute(PUBLISHER_SESSION_PROOF_SQL).fetchone()
        assert proof[:2] == ("legacy_gateway_masquerade", "legacy_gateway_reader")
        assert proof != EXPECTED_SESSION


def wrong_hostname(args):
    try:
        with psycopg.connect(**{**args, "host": "wrong.example.invalid"}):
            raise AssertionError("gateway permitted wrong TLS server identity")
    except psycopg.OperationalError:
        pass


async def exercise(module, ca, pg_port):
    gateway = module.DatabaseGateway(module.GatewayConfig(
        target_host="127.0.0.1", target_port=pg_port, bind_host="127.0.0.1",
        bind_port=0, max_connections=1, connect_timeout=3, sslmode="verify-full",
    ))
    server = await asyncio.start_server(gateway.client, "127.0.0.1", 0,
                                        limit=64 * 1024, backlog=1)
    port = server.sockets[0].getsockname()[1]
    try:
        args = await asyncio.to_thread(restricted_queries, port, ca)
        for _ in range(100):
            if gateway.active == 0:
                break
            await asyncio.sleep(0.02)
        assert gateway.active == 0
        await asyncio.to_thread(ambient_port_is_effective, args)
        for _ in range(100):
            if gateway.active == 0:
                break
            await asyncio.sleep(0.02)
        assert gateway.active == 0
        await asyncio.to_thread(wrong_hostname, args)
        for _ in range(100):
            if gateway.active == 0:
                break
            await asyncio.sleep(0.02)
        assert gateway.active == 0
        await asyncio.to_thread(masquerade_is_not_publisher, args)
        for _ in range(100):
            if gateway.active == 0:
                break
            await asyncio.sleep(0.02)
        assert gateway.active == 0
        # The public-fixture TLS rejection must release capacity, not park
        # a legitimate same-identity request.
        await asyncio.to_thread(restricted_queries, port, ca)
    finally:
        server.close()
        await server.wait_closed()
        for _ in range(100):
            if gateway.active == 0:
                break
            await asyncio.sleep(0.02)
        assert gateway.active == 0


def libpq_representation_proof():
    # Validate the exact accepted representation with libpq's parser too.
    # No credentials or endpoints from outside this disposable test.
    left = ("postgresql://control:p:ss@db.example.com:5432/hookstride"
            "?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt")
    right = ("postgresql://%63ontrol:p%3Ass@DB.EXAMPLE.COM/hook%73tride"
             "?sslrootcert=%2frun%2fhookstride-db%2fca.crt&sslmode=verify%2Dfull")
    assert same_direct_tls_database(left, right)
    a, b = (psycopg.conninfo.conninfo_to_dict(uri) for uri in (left, right))
    for opts in (a, b):
        opts["host"] = opts["host"].lower()
        opts["port"] = opts.get("port", "5432")
    assert a == b
    upper = left.replace("postgresql://", "POSTGRESQL://")
    assert not same_direct_tls_database(left, upper)
    try:
        psycopg.conninfo.conninfo_to_dict(upper)
    except psycopg.ProgrammingError:
        pass
    else:
        raise AssertionError("libpq unexpectedly accepted uppercase URI scheme")
    assert not same_direct_tls_database(left, right, right_env={"PGPORT": "6432"})
    print("PASS equivalent direct TLS URI matches actual libpq parsing")


def main():
    libpq_representation_proof()
    old, ca, port = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), int(sys.argv[3])
    current = pathlib.Path("deploy/egress/database_gateway.py")
    modules = (
        load(old, "gateway_4552257_fixture",
             "3279925ec4788f6cb8d08ca97ea9139d1e8c998176abe55bbdb6a448967b9847"),
        load(current, "gateway_current_fixture",
             "3c78cc5d37eb86699dfbe4d23df69cf0cd048486a8ff7cfd3cb7533368d20e8a"),
    )
    for module in modules:
        asyncio.run(exercise(module, ca, port))
        print(f"PASS {module.__name__}: restricted scoped SCRAM-PLUS TLS TCP, "
              "cap, denial and recovery")


if __name__ == "__main__":
    main()
