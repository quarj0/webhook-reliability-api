"""Fail closed if a platform adds a direct Internet route to the staging worker."""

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
        if os.environ.get("HOOKSTRIDE_API_DEV") != "1" or not os.environ.get(
            "WEBHOOK_EGRESS_PROXY"
        ):
            raise ValueError("This entrypoint requires the isolated staging configuration.")
        routes = routed_interfaces(
            Path("/proc/net/route").read_text(), Path("/proc/net/ipv6_route").read_text()
        )
        if routes:
            raise ValueError(
                "Staging worker has a direct default route; remove its external network."
            )
        if not command:
            raise ValueError("A worker command is required.")
    except (OSError, ValueError) as exc:
        print(f"Refusing staging worker startup: {exc}", file=sys.stderr)
        return 78
    os.execvp(command[0], command)


if __name__ == "__main__":
    sys.exit(main())
