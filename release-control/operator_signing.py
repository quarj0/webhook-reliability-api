"""Owner-executed local signing tools. No registry, host admission or network."""

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

DOMAINS = {
    "owner": (
        b"Hookstride retained-bridge publication plan owner v1\x00",
        "retained-bridge-publication-owner-review-v1",
    ),
    "observer": (
        b"Hookstride retained-bridge publication plan observer v1\x00",
        "retained-bridge-publication-observer-v1",
    ),
    "host": (
        b"Hookstride historical serving observation v1\x00",
        "trusted-host-historical-serving-observation-review-only",
    ),
}
SPKI = bytes.fromhex("302a300506032b6570032100")
OPENSSL = "/usr/bin/openssl"


def require(condition):
    if not condition:
        raise ValueError("Local signing operation refused")


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def unique(pairs):
    doc = {}
    for k, v in pairs:
        require(k not in doc)
        doc[k] = v
    return doc


def invalid_number(_):
    raise ValueError("Unexpected numeric evidence")


def checked_json(raw, role):
    require(type(raw) is bytes and 0 < len(raw) <= 64 * 1024)
    try:
        doc = json.loads(
            raw.decode(),
            object_pairs_hook=unique,
            parse_float=invalid_number,
            parse_constant=invalid_number,
        )
    except RecursionError as exc:
        raise ValueError("Excessive signing document depth") from exc
    require(isinstance(doc, dict))
    pending = [(doc, 0)]
    while pending:
        item, depth = pending.pop()
        require(depth <= 16)
        if isinstance(item, dict):
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
    require(raw == canonical(doc))
    require(doc.get("kind") == DOMAINS[role][1])
    return doc


def private_directory(path):
    require(path.is_absolute() and path.resolve(strict=True) == path)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid())
    require(stat.S_IMODE(info.st_mode) == 0o700)
    require(
        not set(os.listxattr(path, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )


def private_file(path):
    private_directory(path.parent)
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1)
    require(stat.S_IMODE(info.st_mode) == 0o600 and path.resolve(strict=True) == path)
    require(
        not set(os.listxattr(path, follow_symlinks=False))
        & {
            "system.posix_acl_access",
            "system.posix_acl_default",
        }
    )


def openssl(args):
    return subprocess.check_output(
        [OPENSSL, *args],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=15,
        env={"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"]},
    )


def write_new(path, data):
    private_directory(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def public_identity(key):
    private_file(key)
    der = openssl(["pkey", "-in", str(key), "-pubout", "-outform", "DER"])
    require(der.startswith(SPKI) and len(der) == len(SPKI) + 32)
    raw = der[len(SPKI) :]
    return {
        "ed25519_public_key_hex": raw.hex(),
        "sha256_fingerprint": hashlib.sha256(raw).hexdigest(),
    }


def enroll_local_key(directory, role):
    # Local only, explicit owner invocation. No remote enrollment. Existing
    # keys are never overwritten or copied; only public identity returned.
    private_directory(directory)
    require(role in DOMAINS)
    key = directory / f"{role}.pem"
    require(not os.path.lexists(key))
    pem = openssl(["genpkey", "-algorithm", "ED25519"])
    write_new(key, pem)
    return public_identity(key)


def sign_local_document(key, role, raw):
    require(role in DOMAINS and key.name == f"{role}.pem")
    checked_json(raw, role)
    public_identity(key)
    # Ed25519 OpenSSL one-shot requires an input file. Local private temporary
    # data is canonical nonsecret evidence; key is not copied.
    with tempfile.TemporaryDirectory(dir=key.parent) as tmp:
        message = Path(tmp) / "message"
        write_new(message, DOMAINS[role][0] + raw)
        signature = openssl(["pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(message)])
    require(len(signature) == 64)
    return signature


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role", choices=DOMAINS, required=True)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument(
        "--action",
        choices=("enroll-local-key", "sign-reviewed-document", "public-identity"),
        required=True,
    )
    p.add_argument("--confirm", required=True)
    p.add_argument("--document", type=Path)
    p.add_argument("--signature", type=Path)
    a = p.parse_args()
    try:
        require(a.confirm == "owner-reviewed-local-signing-only")
        require(a.directory.resolve() == a.directory)
        if a.action == "enroll-local-key":
            print(json.dumps(enroll_local_key(a.directory, a.role), sort_keys=True))
        elif a.action == "public-identity":
            print(json.dumps(public_identity(a.directory / f"{a.role}.pem"), sort_keys=True))
        else:
            require(a.document is not None and a.document.resolve(strict=True) == a.document)
            with a.document.open("rb") as stream:
                raw = stream.read(64 * 1024 + 1)
            expected = a.directory / f"{a.role}-{hashlib.sha256(raw).hexdigest()}.signature"
            require(a.signature == expected)
            write_new(a.signature, sign_local_document(a.directory / f"{a.role}.pem", a.role, raw))
            print("Signed canonical review evidence locally. Private key not disclosed.")
    # fmt: off -- system Python 3.12 compatibility
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        # fmt: on
        print("Local signing operation refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
