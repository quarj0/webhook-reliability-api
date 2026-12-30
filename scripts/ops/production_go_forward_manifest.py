"""Root-owner authority envelope for exact, separately reviewed Go DDL.

The installed host never interprets or executes SQL. It validates the protected
owner envelope against current immutable source. The reviewed candidate's
command must separately hard-pin the profile, exact files and semantic role
inventory; the envelope is not a general-purpose SQL runner.
"""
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
PROFILE_NAME = re.compile(r"[a-z][a-z0-9-]{2,80}-v[1-9][0-9]{0,2}")
FORWARD_PATH = re.compile(r"dataplane/production_[a-z0-9_]{3,100}\.sql")
SIGNATURE = re.compile(r"hookstride_data\.api_[a-z0-9_]{1,80}\([a-z0-9_,\[\] ]{0,160}\)")
COMMAND_PATH = "apps/controlplane/management/commands/production_expand_go_schema.py"
ROLES = ["hookstride_prod_go_api", "hookstride_prod_go_legacy",
         "hookstride_prod_go_publisher", "hookstride_prod_go_worker"]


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


def forward_paths(paths):
    return {path for path in paths if FORWARD_PATH.fullmatch(path)}


def _entry(item, *, command=False):
    require(type(item) is dict and set(item) == {"path", "blob_sha", "source_sha256"},
            "Invalid Go forward source entry")
    require(type(item["path"]) is str and (
        item["path"] == COMMAND_PATH if command else bool(FORWARD_PATH.fullmatch(item["path"]))
    ) and type(item["blob_sha"]) is str and SHA.fullmatch(item["blob_sha"])
      and type(item["source_sha256"]) is str and DIGEST.fullmatch(item["source_sha256"]),
            "Invalid Go forward source path or digest")
    return item


def validate(value):
    require(type(value) is dict and set(value) == {
        "schema_version", "profile", "role_profile", "runtime_roles",
        "api_before", "api_after", "semantic_contract_sha256",
        "old_revision", "candidate_revision", "database", "target_id",
        "pre_catalog_sha256", "post_catalog_sha256", "compatibility_proof_sha256",
        "files", "candidate_command",
    }, "Invalid Go forward manifest fields")
    require(type(value["schema_version"]) is int and value["schema_version"] == 2,
            "Unsupported Go forward authority envelope")
    for key, pattern in (
        ("profile", PROFILE_NAME), ("role_profile", PROFILE_NAME),
        ("old_revision", SHA), ("candidate_revision", SHA), ("database", DATABASE),
        ("target_id", UUID), ("pre_catalog_sha256", DIGEST), ("post_catalog_sha256", DIGEST),
        ("semantic_contract_sha256", DIGEST), ("compatibility_proof_sha256", DIGEST),
    ):
        require(type(value[key]) is str and pattern.fullmatch(value[key]),
                "Invalid Go forward identity")
    require(value["old_revision"] != value["candidate_revision"]
            and value["pre_catalog_sha256"] != value["post_catalog_sha256"]
            and value["target_id"] != "00000000-0000-0000-0000-000000000000",
            "Distinct exact forward identities required")
    require(value["runtime_roles"] == ROLES, "Go runtime role inventory cannot be expanded")
    for key in ("api_before", "api_after"):
        signatures = value[key]
        require(type(signatures) is list and 1 <= len(signatures) <= 64
                and all(type(item) is str and SIGNATURE.fullmatch(item) for item in signatures)
                and signatures == sorted(set(signatures)),
                "Invalid explicit Go API signature inventory")
    require(type(value["files"]) is list and 1 <= len(value["files"]) <= 8,
            "Invalid bounded Go source list")
    names = [_entry(item)["path"] for item in value["files"]]
    require(len(set(names)) == len(names), "Duplicate Go forward SQL file")
    _entry(value["candidate_command"], command=True)
    require(len(canonical(value).encode()) <= MAX_BYTES, "Go envelope size refused")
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
    """Root-only exact reviewed source and command; never candidate self-approval."""
    requested = forward_paths(changed)
    if not requested:
        return None
    value = decode(_private_bytes(path).decode())
    require(value["old_revision"] == active["revision"]
            and value["candidate_revision"] == candidate["revision"],
            "Go forward manifest revision mismatch")
    require(requested == {entry["path"] for entry in value["files"]},
            "Missing, partial or extra Go forward SQL profile")
    for entry in value["files"]:
        name = entry["path"]
        require(name not in old_tree and tree.get(name) == ("blob", "100644", entry["blob_sha"]),
                "Go forward schema is not an exact newly added regular source")
    command = value["candidate_command"]
    require(tree.get(command["path"]) == ("blob", "100644", command["blob_sha"]),
            "Reviewed Go forward candidate command changed")
    raw = _private_bytes(proof_path)
    require(hashlib.sha256(raw).hexdigest() == value["compatibility_proof_sha256"],
            "Go forward compatibility receipt changed")
    proof = json.loads(raw.decode(), object_pairs_hook=_unique)
    keys = (
        "schema_version", "profile", "role_profile", "runtime_roles",
        "api_before", "api_after", "semantic_contract_sha256",
        "old_revision", "candidate_revision", "database", "target_id",
        "pre_catalog_sha256", "post_catalog_sha256", "candidate_command",
    )
    require(type(proof) is dict and set(proof) == set(keys) | {"files_sha256", "rehearsal_receipts"}
            and all(proof[key] == value[key] for key in keys)
            and proof["files_sha256"] == digest(value["files"]),
            "Go forward proof scope/inventory/command mismatch")
    receipts = proof["rehearsal_receipts"]
    require(type(receipts) is list and 0 < len(receipts) <= 16
            and all(type(item) is str and DIGEST.fullmatch(item) for item in receipts)
            and len(set(receipts)) == len(receipts), "Invalid Go forward rehearsal identities")
    return value


def source_bytes(root, entry, *, command=False):
    _entry(entry, command=command)
    path = root / entry["path"]
    require(path.is_file() and not path.is_symlink(), "Go forward source is not regular")
    raw = path.read_bytes()
    git_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw,
                            usedforsecurity=False).hexdigest()
    require(len(raw) <= 262144 and git_blob == entry["blob_sha"]
            and hashlib.sha256(raw).hexdigest() == entry["source_sha256"],
            "Go forward source bytes changed")
    return raw.decode()
