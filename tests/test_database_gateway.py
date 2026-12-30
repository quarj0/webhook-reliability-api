"""Database isolation preserves TLS identity, bounded streams and fail-closed gates."""

import asyncio
from dataclasses import replace
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import pytest
import yaml
from django.core.exceptions import ImproperlyConfigured

from config.db_url import parse_postgres_url
from deploy.egress import database_gateway as gateway
from deploy.egress import enforce_worker_isolation as isolation
from deploy.egress import start_worker

DSN = "postgresql://fixture:private-fixture-password@db.example.test:25060/app?sslmode=verify-full"
ENV = {
    "HOOKSTRIDE_WORKER_ISOLATION": "production",
    "POSTGRES_CONNECT_HOSTADDR": "10.240.242.4",
    "POSTGRES_CONNECT_PORT": "5432",
    "WEBHOOK_EGRESS_PROXY": "http://10.240.242.3:3128",
    "DATABASE_URL": DSN,
}


def test_production_topology_isolates_worker_without_rerouting_the_control_plane():
    root = Path(__file__).resolve().parents[1]
    compose = yaml.safe_load((root / "docker-compose.coolify.yml").read_text())
    services = compose["services"]
    worker = services["worker"]
    assert all(compose["networks"][name].get("internal") for name in worker["networks"])
    assert worker["depends_on"]["database-gateway"]["condition"] == "service_healthy"
    for name in ("api", "beat", "migrate"):
        assert "POSTGRES_CONNECT_HOSTADDR" not in services[name]["environment"]
    gateway_service = services["database-gateway"]
    assert not gateway_service.get("ports")
    assert gateway_service["volumes"] == [
        "${HOOKSTRIDE_DB_CA_PATH:-/etc/ssl/certs/ca-certificates.crt}:"
        "/run/hookstride-db/ca.crt:ro"
    ]
    assert set(gateway_service["environment"]) == {
        "DATABASE_URL",
        "DATABASE_GATEWAY_BIND_HOST",
        "WEBHOOK_DATABASE_IDLE_MODE",
    }
    assert gateway_service["environment"]["DATABASE_URL"] == worker["environment"]["DATABASE_URL"]


def test_private_route_keeps_upstream_hostname_and_tls_policy():
    db = parse_postgres_url(
        DSN + "&sslrootcert=/private/ca.pem&channel_binding=require",
        require_ssl=True,
        connect_hostaddr="10.240.242.4",
        connect_port="5432",
    )
    assert db["HOST"] == "db.example.test"
    assert db["PORT"] == 5432
    assert db["OPTIONS"] == {
        "sslmode": "verify-full",
        "sslrootcert": "/private/ca.pem",
        "channel_binding": "require",
        "hostaddr": "10.240.242.4",
        "connect_timeout": 8,
    }


@pytest.mark.parametrize(
    "host,port",
    [
        ("10.0.0.1", ""),
        ("", "5432"),
        ("8.8.8.8", "5432"),
        ("0.0.0.0", "5432"),
        ("bad", "5432"),
        ("10.0.0.1", "0"),
    ],
)
def test_invalid_route_is_rejected_without_dsn_leak(host, port):
    with pytest.raises(ImproperlyConfigured) as caught:
        parse_postgres_url(DSN, connect_hostaddr=host, connect_port=port)
    assert "private-fixture-password" not in str(caught.value)


def test_gateway_target_is_fixed_and_health_check_cannot_downgrade_tls():
    with patch.dict("os.environ", {"DATABASE_URL": DSN}):
        config = gateway.GatewayConfig.from_env()
        assert (config.target_host, config.target_port, config.sslmode) == (
            "db.example.test",
            25060,
            "verify-full",
        )
        with patch("psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            cursor = connection.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = (1,)
            gateway.check_database(config)
            assert connect.call_args.kwargs == {
                "host": "db.example.test",
                "hostaddr": "10.240.242.4",
                "port": 5432,
                "sslmode": "verify-full",
                "connect_timeout": 8,
            }


@pytest.mark.parametrize(
    "dsn",
    [
        DSN.replace("verify-full", "disable"),
        DSN.replace("verify-full", "prefer"),
        DSN + "&sslmode=require",
        "postgresql://fixture:private-fixture-password@/app",
    ],
)
def test_gateway_invalid_configuration_does_not_expose_credentials(dsn, capsys):
    with patch.dict("os.environ", {"DATABASE_URL": dsn}):
        assert gateway.main(["--check"]) == 1
    assert "private-fixture-password" not in capsys.readouterr().err


def test_production_startup_requires_gateway_profile_and_no_default_route():
    private = "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
    with (
        patch.dict("os.environ", ENV),
        patch("pathlib.Path.read_text", side_effect=[private, ""]),
        patch("os.execvp") as execute,
    ):
        start_worker.main(["celery", "worker"])
        execute.assert_called_once_with("celery", ["celery", "worker"])
    with (
        patch.dict("os.environ", {**ENV, "POSTGRES_CONNECT_HOSTADDR": ""}),
        patch("os.execvp") as execute,
    ):
        assert start_worker.main(["celery"]) == 78
        execute.assert_not_called()


def test_production_host_hook_requires_same_healthy_database_before_detach():
    worker = {
        "Config": {"Env": [f"{k}={v}" for k, v in ENV.items()]},
        "NetworkSettings": {"Networks": {"private": {"IPAddress": "10.240.242.2"}}},
    }
    proxy = {
        "Config": {
            "Labels": {
                "com.docker.compose.project": "production",
                "com.docker.compose.service": "database-gateway",
            },
            "Env": ["DATABASE_URL=" + DSN],
        },
        "State": {"Health": {"Status": "healthy"}},
        "NetworkSettings": {"Networks": {"private": {"IPAddress": "10.240.242.4"}}},
    }
    isolation.validate_gateway(worker, proxy, "production")
    proxy["State"]["Health"]["Status"] = "unhealthy"
    with pytest.raises(ValueError, match="healthy gateway"):
        isolation.validate_gateway(worker, proxy, "production")
    proxy["State"]["Health"]["Status"] = "healthy"
    proxy["Config"]["Env"] = ["DATABASE_URL=" + DSN.replace("/app?", "/other?")]
    with pytest.raises(ValueError) as caught:
        isolation.validate_gateway(worker, proxy, "production")
    assert "private-fixture-password" not in str(caught.value)


class GatewayStreamTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.remote_connections = 0

        async def reply(reader, writer):
            self.remote_connections += 1
            data = await reader.read()
            writer.write(data[::-1])
            await writer.drain()
            await gateway.close(writer)

        self.remote = await asyncio.start_server(reply, "127.0.0.1", 0)
        port = self.remote.sockets[0].getsockname()[1]
        self.proxy = gateway.DatabaseGateway(
            gateway.GatewayConfig(
                "127.0.0.1",
                port,
                "127.0.0.1",
                0,
                max_connections=1,
            )
        )
        self.server = await asyncio.start_server(self.proxy.client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        self.remote.close()
        await self.server.wait_closed()
        await self.remote.wait_closed()

    async def test_binary_stream_and_half_close_preserve_response(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        data = bytes(range(256)) * 4096
        writer.write(data)
        await writer.drain()
        writer.write_eof()
        assert await asyncio.wait_for(reader.read(), 3) == data[::-1]
        await gateway.close(writer)

    async def test_connection_cap_rejects_excess_without_interrupting_active_client(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        extra_reader, extra_writer = await asyncio.open_connection("127.0.0.1", self.port)
        assert await asyncio.wait_for(extra_reader.read(), 2) == b""
        await gateway.close(extra_writer)
        writer.write(b"existing session")
        writer.write_eof()
        assert await asyncio.wait_for(reader.read(), 2) == b"noisses gnitsixe"
        await gateway.close(writer)

    async def test_upstream_failure_releases_capacity(self):
        self.remote.close()
        await self.remote.wait_closed()
        self.proxy.config = replace(self.proxy.config, connect_timeout=0.1)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(b"startup")
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 2) == b""
        await gateway.close(writer)
        for _ in range(20):
            if self.proxy.active == 0:
                break
            await asyncio.sleep(0.01)
        assert self.proxy.active == 0

    async def test_idle_streams_close_and_release_the_connection_budget(self):
        self.proxy.config = replace(self.proxy.config, idle_timeout=0.05)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(b"startup")
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 2) == b""
        await gateway.close(writer)
        for _ in range(20):
            if self.proxy.active == 0:
                break
            await asyncio.sleep(0.01)
        assert self.proxy.active == 0

    async def test_listener_probe_does_not_open_an_upstream_database_connection(self):
        _reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        await gateway.close(writer)
        for _ in range(20):
            if self.proxy.active == 0:
                break
            await asyncio.sleep(0.01)
        assert self.remote_connections == 0
        assert self.proxy.active == 0


    async def test_drain_preserves_existing_session_and_closes_listener(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            writer.write(b"existing session")
            await writer.drain()
            for _ in range(100):
                if self.proxy.active == 1:
                    break
                await asyncio.sleep(0.01)
            assert self.proxy.active == 1
            draining = asyncio.create_task(self.proxy.drain(self.server, timeout=3))
            await asyncio.sleep(0)
            assert not self.proxy.accepting
            assert not draining.done()
            writer.write_eof()
            assert await asyncio.wait_for(reader.read(), 2) == b"noisses gnitsixe"
            await gateway.close(writer)
            await draining
            assert self.proxy.active == 0
        finally:
            await gateway.close(writer)

    async def test_unfinished_session_fails_drain_instead_of_reporting_success(self):
        _, writer = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            for _ in range(100):
                if self.proxy.active == 1:
                    break
                await asyncio.sleep(0.01)
            assert self.proxy.active == 1
            with pytest.raises(TimeoutError):
                await self.proxy.drain(self.server, timeout=0.05)
            assert not self.proxy.accepting
            assert self.proxy.active == 1
        finally:
            await gateway.close(writer)
            await asyncio.wait_for(self.proxy.drained.wait(), 2)


def test_idle_gateway_health_is_listener_only_but_explicit_sql_check_remains():
    with (
        patch.dict("os.environ", {"DATABASE_URL": DSN, "WEBHOOK_DATABASE_IDLE_MODE": "1"}),
        patch.object(gateway.socket, "create_connection") as listener,
        patch.object(gateway, "check_database") as sql,
    ):
        assert gateway.main(["--health-check"]) == 0
        listener.assert_called_once()
        sql.assert_not_called()
        assert gateway.main(["--check"]) == 0
        sql.assert_called_once()
