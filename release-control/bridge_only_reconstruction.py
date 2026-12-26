"""Rebuild only the pinned local historical base from verified bridge layer bytes.

No Docker, package or network operation here. Never extract layer paths into
the host filesystem. The resulting archive is for a separate isolated classic
reader only, not deployment or original registry publication.
"""

import gzip
import hashlib
import json
import os
import re
import stat
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

MAX_MEMBER = 4 * 1024**3
MAX_TOTAL = 8 * 1024**3
MAX_OUTER = 12 * 1024**3
MAX_DOC = 1024**2
CONFIG = "sha256:42c760e9a034b81af7d979005b0138ece26820f7069c0c9fff84afaf4396f52c"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def require(condition):
    if not condition:
        raise ValueError("Bridge-only base reconstruction refused")


def sha(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def unique(pairs):
    doc = {}
    for k, v in pairs:
        require(k not in doc)
        doc[k] = v
    return doc


def name(path):
    require(
        isinstance(path, str) and 0 < len(path) <= 1024 and "\\" not in path and "\x00" not in path
    )
    path = path.removeprefix("./").rstrip("/")
    p = PurePosixPath(path)
    require(path and not p.is_absolute() and ".." not in p.parts and str(p) == path and path != ".")
    return path


def check_outer(path):
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    require(1024 <= info.st_size <= MAX_OUTER and info.st_size % 512 == 0)
    with path.open("rb") as stream:
        stream.seek(-1024, os.SEEK_END)
        require(stream.read(1024) == bytes(1024))


def members(archive):
    result = {}
    for entry in archive:
        normalized = name(entry.name)
        require(normalized not in result and len(result) < 1024)
        # The OUTER docker-save archive must contain only regular files and
        # dirs. Nested filesystem tar bytes are never extracted by this code.
        require(entry.isfile() or entry.isdir())
        require(0 <= entry.size <= MAX_MEMBER)
        result[normalized] = entry
    return result


def read_member(archive, entries, key, maximum):
    entry = entries[name(key)]
    require(entry.isfile() and 0 < entry.size <= maximum)
    stream = archive.extractfile(entry)
    require(stream is not None)
    data = stream.read(maximum + 1)
    require(len(data) == entry.size and len(data) <= maximum)
    return data


def copy_layer(archive, entries, key, expected, destination, remaining):
    entry = entries[name(key)]
    require(entry.isfile() and 0 < entry.size <= MAX_MEMBER)
    source = archive.extractfile(entry)
    require(source is not None)
    magic = source.read(2)
    source.seek(0)
    compressed = magic == b"\x1f\x8b"
    reader = gzip.GzipFile(fileobj=source, mode="rb") if compressed else source
    hashed = hashlib.sha256()
    size = 0
    try:
        with destination.open("xb") as output:
            while True:
                block = reader.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                require(size <= MAX_MEMBER and size <= remaining)
                hashed.update(block)
                output.write(block)
        require(size > 0 and "sha256:" + hashed.hexdigest() == expected)
        # Verify complete archive tail. Layer tar bytes include the original
        # approved symlinks/whiteouts; they are never extracted here.
        require(size % 512 == 0 and size >= 1024)
        with destination.open("rb") as stream:
            stream.seek(-1024, os.SEEK_END)
            require(stream.read(1024) == bytes(1024))
    finally:
        reader.close()
        if compressed:
            source.close()
    return size


def verify_overlay_tar(path, expected, seen):
    """Original reviewed two-file overlay shape, no filesystem extraction."""
    files = []
    with tarfile.open(path, "r:") as archive:
        for entry in archive:
            if entry.isdir() and entry.name.rstrip("/") in {"", "."}:
                continue
            normalized = name(entry.name)
            if entry.isdir():
                require(any(p.startswith(normalized + "/") for p in expected))
                continue
            require(entry.isfile() and normalized in expected and normalized not in seen)
            require((entry.uid, entry.gid, entry.mode) == (10001, 10001, 0o444))
            require(0 < entry.size <= MAX_DOC)
            value = archive.extractfile(entry).read(MAX_DOC + 1)
            require(
                len(value) == entry.size
                and sha(value).removeprefix("sha256:") == expected[normalized]
            )
            files.append(normalized)
            seen.add(normalized)
    require(len(files) == 1)


def add_bytes(archive, name_, raw):
    import io

    info = tarfile.TarInfo(name_)
    info.size = len(raw)
    info.mode = 0o600
    archive.addfile(info, io.BytesIO(raw))


def reconstruct(
    *,
    base_manifest,
    base_config,
    bridge_manifest,
    bridge_digest,
    bridge_archive,
    output,
    local_tag,
    expected_overlay=None,
):
    from production_legacy_bridge_roundtrip import BASE_CONFIG, verify_roundtrip

    require(DIGEST.fullmatch(bridge_digest))
    require(re.fullmatch(r"hookstride-local-base-proof:[a-f0-9]{24,64}", local_tag))
    require(output.is_absolute() and output.parent.resolve() == output.parent)
    require(not os.path.lexists(output))
    parent = output.parent.stat()
    require(parent.st_uid == os.getuid() and parent.st_mode & 0o077 == 0)
    check_outer(bridge_archive)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        work = Path(directory)
        with tarfile.open(bridge_archive, "r:") as archive:
            entries = members(archive)
            manifest = json.loads(
                read_member(archive, entries, "manifest.json", MAX_DOC), object_pairs_hook=unique
            )
            require(
                isinstance(manifest, list) and len(manifest) == 1 and isinstance(manifest[0], dict)
            )
            item = manifest[0]
            layer_paths = item["Layers"]
            require(isinstance(layer_paths, list) and len(layer_paths) == 9)
            layer_paths = [name(path) for path in layer_paths]
            require(len(set(layer_paths)) == 9)
            config_path = name(item["Config"])
            require(config_path not in layer_paths)
            bridge_config = read_member(archive, entries, config_path, MAX_DOC)
            require(sha(bridge_config) == CONFIG)
            bridge_doc = json.loads(bridge_config, object_pairs_hook=unique)
            diff_ids = bridge_doc["rootfs"]["diff_ids"]
            proof = verify_roundtrip(
                base_manifest=base_manifest,
                base_config=base_config,
                bridge_manifest=bridge_manifest,
                bridge_config=bridge_config,
                pushed_manifest_digest=bridge_digest,
                built_config_id=CONFIG,
                built_diff_ids=diff_ids,
            )
            total = 0
            seen = set()
            for index, (path, diff_id) in enumerate(zip(layer_paths, diff_ids, strict=True)):
                target = work / f"{index}.tar"
                total += copy_layer(archive, entries, path, diff_id, target, MAX_TOTAL - total)
                if index >= 7:
                    if expected_overlay is not None:
                        verify_overlay_tar(target, expected_overlay, seen)
                    target.unlink()
            if expected_overlay is not None:
                require(seen == set(expected_overlay))
        # Old config bytes are immutable and already authenticated by the
        # original roundtrip verifier. All first-seven tar bytes independently
        # match ordered base diffIDs. Controlled Docker-load member names only.
        config_name = BASE_CONFIG.removeprefix("sha256:") + ".json"
        names = [f"layers/{i}.tar" for i in range(7)]
        local_manifest = [{"Config": config_name, "RepoTags": [local_tag], "Layers": names}]
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream, tarfile.open(fileobj=stream, mode="w") as archive:
            add_bytes(archive, config_name, base_config)
            for index, layer_name in enumerate(names):
                path = work / f"{index}.tar"
                info = tarfile.TarInfo(layer_name)
                info.size = path.stat().st_size
                info.mode = 0o600
                with path.open("rb") as layer:
                    archive.addfile(info, layer)
            add_bytes(
                archive, "manifest.json", json.dumps(local_manifest, separators=(",", ":")).encode()
            )
        return {
            "kind": "bridge-only-local-historical-base-archive-review-only",
            "bridge_manifest": bridge_digest,
            "bridge_config": CONFIG,
            "base_config": BASE_CONFIG,
            "base_diff_ids": diff_ids[:7],
            "bridge_diff_ids": diff_ids,
            "local_tag": local_tag,
            "roundtrip": proof,
            "deployment_authorized": False,
        }
