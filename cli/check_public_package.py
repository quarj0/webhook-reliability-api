"""Validate public CLI distributions without installing or executing them."""

import re
import sys
import tarfile
import tomllib
import zipfile
from email import policy
from email.parser import BytesParser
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


def metadata_description(raw: bytes) -> str:
    """Core Metadata stores its description as a UTF-8 body, not MIME text."""
    normalized = raw.replace(b"\r\n", b"\n")
    _, separator, body = normalized.partition(b"\n\n")
    if not separator:
        raise SystemExit("Package metadata description is missing")
    return body.decode("utf-8", errors="strict")


def main() -> None:
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    wheels = list(dist.glob("*.whl"))
    sdists = list(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit("Expected exactly one wheel and one source distribution")
    check_wheel(wheels[0])
    check_sdist(sdists[0])
    with zipfile.ZipFile(wheels[0]) as archive:
        metadata_name = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        raw_metadata = archive.read(metadata_name)
        metadata = BytesParser(policy=policy.default).parsebytes(raw_metadata)
        description = metadata_description(raw_metadata)
        print("Public wheel contents:", ", ".join(archive.namelist()))
    with tarfile.open(sdists[0], "r:gz") as archive:
        info = next(member for member in archive.getmembers() if member.name.endswith("/PKG-INFO"))
        raw_sdist_metadata = archive.extractfile(info).read()
        sdist_metadata = BytesParser(policy=policy.default).parsebytes(raw_sdist_metadata)
        print("Public source distribution contents:", ", ".join(archive.getnames()))
    project = tomllib.loads(Path(__file__).with_name("pyproject.toml").read_text(encoding="utf-8"))["project"]
    for item in (metadata, sdist_metadata):
        for field, expected in (("Name", project["name"]), ("Version", project["version"]),
                                ("Requires-Python", project["requires-python"])):
            if item[field] != expected:
                raise SystemExit(f"Package metadata mismatch: {field}")
    if description != metadata_description(raw_sdist_metadata):
        raise SystemExit("Wheel and source distribution descriptions differ")
    if description.strip() != Path(__file__).with_name("README.md").read_text(encoding="utf-8").strip():
        raise SystemExit("Built package description differs from reviewed README")
    print("Public CLI package contents validated")
    print("Public package:", metadata["Name"], metadata["Version"])
    print("Summary:", metadata["Summary"])
    print("Requires-Python:", metadata["Requires-Python"])
    print("Project URLs:", metadata.get_all("Project-URL", []))
    print("----- BEGIN PUBLIC PYPI DESCRIPTION -----")
    print(description)
    print("----- END PUBLIC PYPI DESCRIPTION -----")


if __name__ == "__main__":
    main()
