"""Export exact historical metadata only, inside the exclusive retained daemon.

Never print raw image metadata. No registry writes, secret uploads or deployment.
"""

import argparse
import base64
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path

from bridge_only_reconstruction import check_outer, members, read_member
from owner_publication_writer import (
    BASE,
    check_daemon,
    private_dir,
    raw_manifest,
    run,
    verify_retained_lock,
)
from owner_rehearsal_gate import require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/ops"))
from production_legacy_bridge_roundtrip import (  # noqa: E402
    BASE_CONFIG,
    BASE_DIFF_IDS,
    config,
    digest,
    manifest,
)


def validate_metadata(raw_manifest_bytes, raw_config):
    base = manifest(raw_manifest_bytes, BASE.rsplit("@", 1)[1], 7)
    original = config(raw_config, BASE_CONFIG, base)
    ordered = (json.dumps(original["rootfs"]["diff_ids"], separators=(",", ":")) + "\n").encode()
    require(digest(ordered) == "sha256:" + BASE_DIFF_IDS)
    # GitHub secret limit is 48 KiB, including base64 expansion.
    require(
        all(len(base64.b64encode(raw)) <= 48 * 1024 for raw in (raw_manifest_bytes, raw_config))
    )


def export(directory):
    private_dir(directory.parent)
    private_dir(directory)
    require(not any(directory.iterdir()))
    verify_retained_lock()
    check_daemon()
    raw = raw_manifest(BASE, BASE.rsplit("@", 1)[1])
    with tempfile.TemporaryDirectory(prefix="hookstride-private-base-metadata-") as tmp:
        save = Path(tmp) / "base.tar"
        run(["docker", "image", "save", "-o", str(save), BASE], timeout=600)
        check_outer(save)
        with tarfile.open(save, "r:") as tar:
            entries = members(tar)
            docs = json.loads(read_member(tar, entries, "manifest.json", 1024**2))
            require(isinstance(docs, list) and len(docs) == 1 and len(docs[0]["Layers"]) == 7)
            conf = read_member(tar, entries, docs[0]["Config"], 1024**2)
        validate_metadata(raw, conf)
    verify_retained_lock()
    private_dir(directory)
    require(not any(directory.iterdir()))
    for name, data in (("base.manifest", raw), ("base.config", conf)):
        fd = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    return {
        "kind": "private-base-metadata-export-only",
        "manifest": digest(raw),
        "config": digest(conf),
        "manifest_bytes": len(raw),
        "config_bytes": len(conf),
        "secret_upload": False,
        "publication_authorized": False,
        "deployment_authorized": False,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--confirm", required=True)
    args = p.parse_args()
    try:
        require(args.confirm == "owner-approved-private-metadata-export-only")
        print(json.dumps(export(args.directory), sort_keys=True))
    except Exception:
        # Never expose config content in tracebacks or exception values.
        print("Private metadata export refused; no secret upload or publication.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
