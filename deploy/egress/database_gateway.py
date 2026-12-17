"""Bounded TCP forwarding to the single operator-configured PostgreSQL target.

TLS remains end to end between libpq and PostgreSQL. No SQL, credentials,
payloads, destination selection or generic proxy protocol is accepted here.
"""

import argparse
import asyncio
import os
import signal
import socket
import sys
from contextlib import suppress
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import parse_qsl, urlsplit


@dataclass(frozen=True)
class GatewayConfig:
    target_host: str
    target_port: int
    bind_host: str = "10.240.242.4"
    bind_port: int = 5432
    max_connections: int = 128
    connect_timeout: float = 10.0
    sslmode: str = "require"
    idle_timeout: float = 120.0

    @classmethod
    def from_env(cls):
        try:
            target = urlsplit(os.environ.get("DATABASE_URL", ""))
            bind = ip_address(os.getenv("DATABASE_GATEWAY_BIND_HOST", "10.240.242.4"))
            if (
                target.scheme not in {"postgres", "postgresql"}
                or not target.hostname
                or not target.username
                or not target.password
                or not target.path.strip("/")
                or target.fragment
                or bind.is_unspecified
                or not bind.is_private
            ):
                raise ValueError
            port = target.port or 5432
            if not 1 <= port <= 65535:
                raise ValueError
            modes = [value for key, value in parse_qsl(target.query) if key == "sslmode"]
            mode = modes[0] if modes else "require"
            if len(modes) > 1 or mode not in {"require", "verify-ca", "verify-full"}:
                raise ValueError
            return cls(target.hostname, port, str(bind), sslmode=mode)
        except ValueError, UnicodeError:
            raise ValueError("Invalid private database gateway configuration.") from None


async def close(writer):
    writer.close()
    with suppress(OSError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), timeout=2)


class DatabaseGateway:
    def __init__(self, config):
        self.config = config
        self.active = 0
        self.accepting = True
        self.drained = asyncio.Event()
        self.drained.set()

    async def client(self, reader, writer):
        # No await between the limit check and reservation: concurrent accepts
        # cannot create unbounded waiting tasks or upstream connections.
        if not self.accepting or self.active >= self.config.max_connections:
            await close(writer)
            return
        self.active += 1
        self.drained.clear()
        upstream = None
        copies = []
        try:
            # A TCP listener probe must not create a database connection.
            # PostgreSQL clients send their startup/SSL request first; forward
            # those bytes unchanged once there is actual traffic to relay.
            first = await asyncio.wait_for(
                reader.read(64 * 1024), timeout=self.config.connect_timeout
            )
            if not first:
                return
            remote_reader, upstream = await asyncio.wait_for(
                asyncio.open_connection(self.config.target_host, self.config.target_port),
                timeout=self.config.connect_timeout,
            )
            upstream.write(first)
            await upstream.drain()

            async def copy(source, target):
                while chunk := await asyncio.wait_for(
                    source.read(64 * 1024), timeout=self.config.idle_timeout
                ):
                    target.write(chunk)
                    await target.drain()
                if target.can_write_eof():
                    target.write_eof()

            copies = [
                asyncio.create_task(copy(reader, upstream)),
                asyncio.create_task(copy(remote_reader, writer)),
            ]
            await asyncio.gather(*copies)
        except OSError, TimeoutError:
            # Neither peer exceptions nor the DSN/traffic enter logs.
            pass
        finally:
            for task in copies:
                task.cancel()
            await asyncio.gather(*copies, return_exceptions=True)
            await close(writer)
            if upstream is not None:
                await close(upstream)
            self.active -= 1
            if not self.active:
                self.drained.set()

    async def drain(self, server, *, timeout=30):
        # Consumers must already be fenced and drained by the controller.
        # Stop accepting new sessions; do not sever an existing transaction
        # and report successful shutdown. Timeout propagates as a failure.
        self.accepting = False
        server.close()
        await asyncio.wait_for(self.drained.wait(), timeout=timeout)
        await asyncio.wait_for(server.wait_closed(), timeout=timeout)

    async def serve(self):
        loop = asyncio.get_running_loop()
        stopping = asyncio.Event()
        signals = (signal.SIGTERM, signal.SIGINT)
        for sig in signals:
            loop.add_signal_handler(sig, stopping.set)
        try:
            server = await asyncio.start_server(
                self.client,
                self.config.bind_host,
                self.config.bind_port,
                limit=64 * 1024,
                backlog=self.config.max_connections,
            )
            print("Database gateway listening on its private interface.", flush=True)
            try:
                await stopping.wait()
                await self.drain(server)
            finally:
                server.close()
        finally:
            for sig in signals:
                loop.remove_signal_handler(sig)


def check_database(config, *, worker=False):
    import psycopg

    hostaddr = os.getenv("POSTGRES_CONNECT_HOSTADDR", "") if worker else config.bind_host
    port = os.getenv("POSTGRES_CONNECT_PORT", "") if worker else config.bind_port
    if not hostaddr or not port:
        raise ValueError("Missing private worker database route.")
    # HOST in the original DSN still validates the upstream certificate.
    with (
        psycopg.connect(
            os.environ["DATABASE_URL"],
            host=config.target_host,
            hostaddr=hostaddr,
            port=port,
            sslmode=config.sslmode,
            connect_timeout=8,
        ) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute("SELECT 1")
        if cursor.fetchone() != (1,):
            raise ValueError("Database gateway check failed.")
    print("PASS: PostgreSQL reachable through the private gateway")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--check-worker", action="store_true")
    mode.add_argument("--health-check", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = GatewayConfig.from_env()
        if args.health_check:
            idle = os.getenv("WEBHOOK_DATABASE_IDLE_MODE", "0").strip().lower()
            if idle in {"1", "true", "yes", "on"}:
                with socket.create_connection((config.bind_host, config.bind_port), timeout=3):
                    pass
                print("PASS: private PostgreSQL gateway listener (SQL sampled separately)")
            elif idle in {"0", "false", "no", "off", ""}:
                check_database(config)
            else:
                raise ValueError("Invalid database idle mode.")
        elif args.check or args.check_worker:
            check_database(config, worker=args.check_worker)
        else:
            asyncio.run(DatabaseGateway(config).serve())
    except Exception as exc:
        # The exception text can contain connection credentials. Emit type only.
        print("Database gateway failed: " + type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
