"""Fail closed if a platform adds a direct Internet route to an isolated worker."""

import os
import sys
from pathlib import Path


def routed_interfaces(ipv4: str, ipv6: str) -> set[str]:
    interfaces = set()
    for line in ipv4.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            raise ValueError("Invalid IPv4 route table.")
        flags = int(fields[3], 16)
        if fields[1] == "00000000" and fields[7] == "00000000" and flags & 1:
            interfaces.add(fields[0])
    for line in ipv6.splitlines():
        fields = line.split()
        if len(fields) != 10:
            raise ValueError("Invalid IPv6 route table.")
        flags = int(fields[8], 16)
        if fields[0] == "0" * 32 and fields[1] == "00" and flags & 1 and not flags & 0x200:
            interfaces.add(fields[9])
    return interfaces


def main(argv=None):
    command = sys.argv[1:] if argv is None else argv
    try:
        production = os.environ.get("HOOKSTRIDE_WORKER_ISOLATION") == "production"
        if production:
            if (
                os.environ.get("HOOKSTRIDE_API_DEV") == "1"
                or os.environ.get("POSTGRES_CONNECT_HOSTADDR") != "10.240.242.4"
                or os.environ.get("POSTGRES_CONNECT_PORT") != "5432"
                or os.environ.get("WEBHOOK_EGRESS_PROXY") != "http://10.240.242.3:3128"
            ):
                raise ValueError("Production isolation requires both configured private gateways.")
        elif os.environ.get("HOOKSTRIDE_API_DEV") != "1" or not os.environ.get(
            "WEBHOOK_EGRESS_PROXY"
        ):
            raise ValueError("This entrypoint requires an explicit isolated worker profile.")
        routes = routed_interfaces(
            Path("/proc/net/route").read_text(), Path("/proc/net/ipv6_route").read_text()
        )
        if routes:
            raise ValueError(
                "Isolated worker has a direct default route; run its verified deployment hook."
            )
        if not command:
            raise ValueError("A worker command is required.")
    except (OSError, ValueError) as exc:
        print(f"Refusing isolated worker startup: {exc}", file=sys.stderr)
        return 78
    os.execvp(command[0], command)


if __name__ == "__main__":
    sys.exit(main())
