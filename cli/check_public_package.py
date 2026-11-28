"""Validate public CLI distributions without installing or executing them."""

import re
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

INTERNAL = re.compile(
    r"\b(?:coolify|contabo|release gates?|staging verification)\b"
    r"|WEBHOOK_(?:INGRESS|LOCAL_FORWARDING)_ENABLED"
    r"|python\s+manage\.py|github\.com/quarj0/webhook-reliability-api"
    r"|hookstride\.voteeasy\.net"
    r"|synthetic provider events|do not claim exactly.once behavior"
    r"|production/customer|dedicated development sources and receivers",
    re.IGNORECASE,
)


def check_document(name: str, raw: bytes) -> None:
    if INTERNAL.search(raw.decode("utf-8")):
        raise SystemExit(f"Internal or obsolete documentation in {name}")


def check_sdist(path: Path) -> None:
    with tarfile.open(path, "r:gz") as archive:
        found = set()
        for member in archive.getmembers():
            parts = PurePosixPath(member.name).parts
            if member.isdir():
                continue
            if not member.isfile() or len(parts) < 2 or ".." in parts or parts[0] == "/":
                raise SystemExit(f"Unexpected source distribution entry: {member.name}")
            relative = "/".join(parts[1:])
            if relative in {"README.md", "pyproject.toml", "PKG-INFO"}:
                check_document(member.name, archive.extractfile(member).read())
                found.add(relative)
            elif relative == ".gitignore":
                # Hatchling includes the VCS ignore file even with an explicit
                # source-distribution include list. Check it for internal text.
                check_document(member.name, archive.extractfile(member).read())
            elif not relative.startswith("src/hookstride_cli/"):
                raise SystemExit(f"Unexpected source distribution file: {relative}")
        if found != {"README.md", "pyproject.toml", "PKG-INFO"}:
            raise SystemExit("Required source distribution metadata is missing")


def check_wheel(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        found = 0
        for name in archive.namelist():
            parts = PurePosixPath(name).parts
            if not parts or ".." in parts or parts[0] == "/":
                raise SystemExit(f"Invalid wheel entry: {name}")
            if parts[0] == "hookstride_cli":
                continue
            if not parts[0].endswith(".dist-info"):
                raise SystemExit(f"Unexpected wheel file: {name}")
            if len(parts) == 2 and parts[1] == "METADATA":
                check_document(name, archive.read(name))
                found += 1
        if found != 1:
            raise SystemExit("Expected exactly one wheel METADATA file")


def main() -> None:
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    wheels = list(dist.glob("*.whl"))
    sdists = list(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit("Expected exactly one wheel and one source distribution")
    check_wheel(wheels[0])
    check_sdist(sdists[0])
    print("Public CLI package contents validated")


if __name__ == "__main__":
    main()
