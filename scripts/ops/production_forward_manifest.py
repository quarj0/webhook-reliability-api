"""Exact, separately owner-reviewed forward migration authority.

This module does not authorize any production migration by itself. The host
must read the protected manifest and evidence, match the serving/candidate
revisions and immutable migration blobs, then pass the same bounded manifest
to the candidate's existing schema command. No wildcard or self-approval.
"""

import hashlib
import json
import os
import re
import stat

MAX_BYTES = 32768
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
APP = re.compile(r"[A-Za-z0-9_]{1,128}")
NAME = re.compile(r"[0-9][A-Za-z0-9_]{0,127}")
DATABASE = re.compile(r"[A-Za-z0-9_.-]{1,63}")
# These are eligible for exact owner review, not automatic permission.
# Destructive changes and arbitrary RunSQL remain outside this path.
OPERATIONS = frozenset({
    "CreateModel", "AddField", "AlterField", "AddConstraint", "AddIndex", "RunPython",
})


# Only these immutable historical CHECK replacements are eligible. The ordinary
# operation set still contains no arbitrary constraint removal.
EXACT_CHECK_REPLACEMENTS = {
    ("webhooks", "0021_scoped_event_key_issuance"): (
        "852800cc81f6eedb767feb625e57c6b614bd654c",
        "00c29c2fae9d84536d6d1d2424aba8f56833d01b0c244de594e7a2b1bd3ab9df",
        ("RemoveConstraint", "AddConstraint", "RunPython"),
        "apikey", "wh_api_key_legacy_scope_only",
    ),
    ("webhooks", "0024_polling_destination_transport"): (
        "f0245a87243b9da40f9e8176dca9da7e6b0003f7",
        "12201435027f86890051d6b496a6cbcec7869821f495904b694f5c995082eba1",
        ("RemoveConstraint", "AddConstraint", "RunPython"),
        "endpoint", "wh_endpoint_http_transport_only",
    ),
    ("webhooks", "0025_scoped_project_key_issuance"): (
        "7866c4a62c44d3f57afeec722e4b0924c8b96f8e",
        "70fc8e923e9ac7c268d86b2f8c894024eeb75bbb1248e1afa784c87058390707",
        ("RunPython", "RemoveConstraint", "AddConstraint", "RunPython"),
        "apikey", "wh_api_key_event_scopes_only",
    ),
    ("webhooks", "0026_scoped_project_resource_keys"): (
        "ed31702a36520ebed6dbb2c99677f345b63b456a",
        "d1b59f7dfb547dfb54567d4743cfa082e4c88d843bb4c98b19f3130e7c814bb0",
        ("RunPython", "RemoveConstraint", "RunPython"),
        "apikey", "wh_api_key_event_scopes_only",
    ),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate reviewed migration manifest key")
        result[key] = value
    return result


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def manifest_digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def validate(value):
    require(type(value) is dict and set(value) == {
        "schema_version", "old_revision", "candidate_revision", "database",
        "compatibility_proof_sha256", "migrations",
    }, "Invalid reviewed migration manifest fields")
    require(type(value["schema_version"]) is int and value["schema_version"] == 1,
            "Unsupported reviewed migration manifest version")
    for key, pattern in (("old_revision", SHA), ("candidate_revision", SHA),
                         ("database", DATABASE), ("compatibility_proof_sha256", DIGEST)):
        require(type(value[key]) is str and pattern.fullmatch(value[key]),
                "Invalid reviewed migration manifest identity")
    require(value["old_revision"] != value["candidate_revision"],
            "Reviewed migration requires distinct revisions")
    entries = value["migrations"]
    require(type(entries) is list and 0 < len(entries) <= 64,
            "Reviewed migration plan must be bounded and nonempty")
    seen = set()
    for item in entries:
        require(type(item) is dict and set(item) == {
            "app", "name", "blob_sha", "source_sha256", "operations",
        }, "Invalid reviewed migration entry")
        for key, pattern in (("app", APP), ("name", NAME),
                             ("blob_sha", SHA), ("source_sha256", DIGEST)):
            require(type(item[key]) is str and pattern.fullmatch(item[key]),
                    "Invalid reviewed migration file identity")
        name = (item["app"], item["name"])
        require(name not in seen, "Duplicate reviewed migration entry")
        seen.add(name)
        operations = item["operations"]
        require(type(operations) is list and len(operations) <= 128
                and all(type(op) is str and (op in OPERATIONS or op == "RemoveConstraint")
                        for op in operations),
                "Unsupported reviewed migration operation")
        if "RemoveConstraint" in operations:
            exact = EXACT_CHECK_REPLACEMENTS.get(name)
            require(exact is not None and (item["blob_sha"], item["source_sha256"],
                    tuple(operations)) == exact[:3],
                    "Unsupported reviewed CHECK replacement identity")
    require(len(canonical(value).encode()) <= MAX_BYTES,
            "Reviewed migration manifest exceeds size bound")
    return value


def decode(raw):
    require(type(raw) is str and 0 < len(raw.encode()) <= MAX_BYTES,
            "Reviewed migration manifest exceeds size bound")
    return validate(json.loads(raw, object_pairs_hook=_unique))


def _private_bytes(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077,
                "Untrusted reviewed migration authority file")
        raw = stream.read(MAX_BYTES + 1)
    require(0 < len(raw) <= MAX_BYTES, "Reviewed migration authority file size refused")
    return raw


def load_host_manifest(path, proof_path, *, active, candidate, allowed_migrations, tree_loader):
    """Use only a separately protected manifest matching the exact live pair."""
    if not os.path.lexists(path):
        return None
    value = decode(_private_bytes(path).decode())
    if value["candidate_revision"] != candidate["revision"]:
        # A completed prior review never authorizes another main revision.
        return None
    require(value["old_revision"] == active["revision"],
            "Reviewed migration serving revision changed")
    tree = tree_loader()
    for item in value["migrations"]:
        key = (item["app"], item["name"])
        path = f"apps/{key[0]}/migrations/{key[1]}.py"
        require(key in allowed_migrations
                and tree.get(path) == ("blob", "100644", item["blob_sha"]),
                "Reviewed migration blob is not an exact new candidate file")
    evidence = _private_bytes(proof_path)
    require(hashlib.sha256(evidence).hexdigest() == value["compatibility_proof_sha256"],
            "Reviewed migration compatibility evidence changed")
    proof = json.loads(evidence.decode(), object_pairs_hook=_unique)
    require(type(proof) is dict and set(proof) == {
        "schema_version", "old_revision", "candidate_revision", "database",
        "migration_entries_sha256", "rehearsal_receipts",
    }, "Invalid reviewed migration compatibility evidence")
    require(type(proof["schema_version"]) is int and proof["schema_version"] == 1
            and all(proof[key] == value[key] for key in (
                "old_revision", "candidate_revision", "database",
            ))
            and proof["migration_entries_sha256"] == manifest_digest(value["migrations"]),
            "Reviewed migration compatibility evidence is for a different release or plan")
    receipts = proof["rehearsal_receipts"]
    require(type(receipts) is list and 0 < len(receipts) <= 16
            and all(type(receipt) is str and DIGEST.fullmatch(receipt) for receipt in receipts)
            and len(set(receipts)) == len(receipts),
            "Invalid reviewed migration rehearsal receipt identities")
    return value
