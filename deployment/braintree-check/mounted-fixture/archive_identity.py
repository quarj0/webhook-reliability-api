"""Read only and record a local Docker archive's tagged amd64 image identity."""

import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path

DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")
MAX_METADATA = 2 * 1024 * 1024


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_identity(path, tag, builder_id):
    if not DIGEST.fullmatch(builder_id):
        raise ValueError("Invalid hosted image identity")
    with tarfile.open(path, mode="r:") as archive:
        def metadata(name, *, digest=None):
            member = archive.getmember(name)
            if not member.isreg() or not 0 < member.size <= MAX_METADATA:
                raise ValueError("Missing or oversized image metadata")
            with archive.extractfile(member) as file:
                raw = file.read(MAX_METADATA + 1)
            actual = "sha256:" + hashlib.sha256(raw).hexdigest()
            if digest is not None and digest != actual:
                raise ValueError("Archive descriptor digest mismatch")
            return json.loads(raw), actual

        def descriptor(digest):
            if not DIGEST.fullmatch(digest):
                raise ValueError("Unexpected image descriptor")
            value, _ = metadata("blobs/sha256/" + digest.split(":")[1], digest=digest)
            return value

        docker_list, _ = metadata("manifest.json")
        if len(docker_list) != 1 or docker_list[0].get("RepoTags") != [tag]:
            raise ValueError("Archive must have exactly one expected named image")
        spec = docker_list[0]["Config"]
        if not re.fullmatch(r"blobs/sha256/[a-f0-9]{64}", spec):
            raise ValueError("Expected OCI content-addressed image config")
        config_digest = "sha256:" + spec.rsplit("/", 1)[1]
        config = descriptor(config_digest)
        if config.get("architecture") != "amd64" or config.get("os") != "linux":
            raise ValueError("Unexpected image platform")
        index, index_digest = metadata("index.json")
        seen = set()
        matching = []

        def walk(item, chain):
            target_digest = item["digest"]
            if len(chain) > 4 or target_digest in chain or len(seen) >= 20:
                raise ValueError("Unexpected OCI descriptor graph")
            platform = item.get("platform", {})
            machine = (platform.get("os"), platform.get("architecture"))
            if platform and machine != ("linux", "amd64"):
                return
            seen.add(target_digest)
            data = descriptor(target_digest)
            chain = (*chain, target_digest)
            if "manifests" in data:
                for inner in data["manifests"]:
                    walk(inner, chain)
            elif data.get("config", {}).get("digest") == config_digest:
                matching.append(chain)

        for item in index["manifests"]:
            walk(item, ())
        if len(matching) != 1:
            raise ValueError("Archive must identify one expected Linux amd64 manifest")
        chain, = matching
        identities = {index_digest, config_digest, *chain}
        if builder_id not in identities:
            raise ValueError("Hosted loaded image ID is not linked to archived image")
    return {
        "file": path.name,
        "archive_sha256": sha256(path),
        "tag": tag,
        "builder_id": builder_id,
        "platform": "linux/amd64",
        "archive_index_digest": index_digest,
        "manifest_descriptor_chain": list(chain),
        "image_manifest_digest": chain[-1],
        "image_config_digest": config_digest,
    }


if __name__ == "__main__":
    filename, expected_tag, expected_builder_id = sys.argv[1:]
    receipt = read_identity(Path(filename), expected_tag, expected_builder_id)
    print(json.dumps(receipt, sort_keys=True))
