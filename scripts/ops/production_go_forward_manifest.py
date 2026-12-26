"""Host/candidate shared exact, owner-reviewed dormant Go DDL authority."""
import hashlib
import json
import os
import re
import stat

MAX_BYTES = 32768
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DATABASE = re.compile(r"[A-Za-z0-9_.-]{1,63}")
PROFILE = "dormant-timing-posture-v1"
# These two independently reviewed files, exact order, no arbitrary SQL or
# optional subsets. This profile does not grant the new definer wrappers.
FILES = (
    {
        "path": "dataplane/production_timing_history_v2_draft.sql",
        "blob_sha": "8e213a9d1a8d58f588265d336680633ae5fb42e7",
        "source_sha256": "34f25796dea7da50f9497750d8284be1d0e77601be875658d1cae1cd4be6ae85",
    },
    {
        "path": "dataplane/production_delivery_security_posture_draft.sql",
        "blob_sha": "d8491ff4111a0e5d65bdb87af0d837590060f5c0",
        "source_sha256": "f93ece127c97a1c2383d45ca650b99ab99ee927429fb26cde11f52d8bb957805",
    },
)
PATHS = frozenset(item["path"] for item in FILES)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate Go forward manifest key")
        result[key] = value
    return result


def validate(value):
    require(type(value) is dict and set(value) == {
        "schema_version", "profile", "old_revision", "candidate_revision", "database",
        "target_id", "pre_catalog_sha256", "post_catalog_sha256", "compatibility_proof_sha256",
        "files",
    }, "Invalid Go forward manifest fields")
    require(type(value["schema_version"]) is int and value["schema_version"] == 1
            and value["profile"] == PROFILE, "Unreviewed Go forward profile")
    for key, pattern in (
        ("old_revision", SHA), ("candidate_revision", SHA), ("database", DATABASE),
        ("target_id", UUID), ("pre_catalog_sha256", DIGEST), ("post_catalog_sha256", DIGEST),
        ("compatibility_proof_sha256", DIGEST),
    ):
        require(type(value[key]) is str and pattern.fullmatch(value[key]),
                "Invalid Go forward identity")
    require(value["old_revision"] != value["candidate_revision"]
            and value["pre_catalog_sha256"] != value["post_catalog_sha256"]
            and value["target_id"] != "00000000-0000-0000-0000-000000000000",
            "Distinct exact forward identities required")
    require(value["files"] == list(FILES), "Unreviewed Go SQL file/order/source")
    return value


def decode(raw):
    require(type(raw) is str and 0 < len(raw.encode()) <= MAX_BYTES,
            "Go forward manifest size refused")
    return validate(json.loads(raw, object_pairs_hook=_unique))


def _private_bytes(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077,
                "Untrusted Go forward authority file")
        raw = file.read(MAX_BYTES + 1)
    require(0 < len(raw) <= MAX_BYTES, "Go forward authority file size refused")
    return raw


def load_host_manifest(path, proof_path, *, active, candidate, changed, old_tree, tree):
    """Root-only and exact source revision, no candidate self-approval."""
    requested = set(changed) & PATHS
    if not requested:
        return None
    require(requested == PATHS, "Partial Go forward schema profile")
    value = decode(_private_bytes(path).decode())
    require(value["old_revision"] == active["revision"]
            and value["candidate_revision"] == candidate["revision"],
            "Go forward manifest revision mismatch")
    for entry in value["files"]:
        name = entry["path"]
        require(name not in old_tree and tree.get(name) == ("blob", "100644", entry["blob_sha"]),
                "Go forward schema is not an exact newly added regular source")
    raw = _private_bytes(proof_path)
    require(hashlib.sha256(raw).hexdigest() == value["compatibility_proof_sha256"],
            "Go forward compatibility receipt changed")
    proof = json.loads(raw.decode(), object_pairs_hook=_unique)
    require(type(proof) is dict and set(proof) == {
        "schema_version", "profile", "old_revision", "candidate_revision", "database",
        "target_id", "pre_catalog_sha256", "post_catalog_sha256", "files_sha256",
        "rehearsal_receipts",
    }, "Invalid Go forward proof")
    require(type(proof["schema_version"]) is int and proof["schema_version"] == 1
            and all(proof[key] == value[key] for key in (
                "profile", "old_revision", "candidate_revision", "database", "target_id",
                "pre_catalog_sha256", "post_catalog_sha256",
            )) and proof["files_sha256"] == digest(value["files"]),
            "Go forward proof scope mismatch")
    receipts = proof["rehearsal_receipts"]
    require(type(receipts) is list and 0 < len(receipts) <= 16
            and all(type(item) is str and DIGEST.fullmatch(item) for item in receipts)
            and len(set(receipts)) == len(receipts), "Invalid Go forward rehearsal identities")
    return value


def source_bytes(root, entry):
    require(entry in FILES, "Unreviewed Go SQL source")
    path = root / entry["path"]
    require(path.is_file() and not path.is_symlink(), "Go forward source is not regular")
    raw = path.read_bytes()
    git_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw,
                            usedforsecurity=False).hexdigest()
    require(len(raw) <= 262144 and git_blob == entry["blob_sha"]
            and hashlib.sha256(raw).hexdigest() == entry["source_sha256"],
            "Go forward source bytes changed")
    return raw.decode()
