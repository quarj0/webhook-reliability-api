"""Compose canonical nonsecret review documents; no keys or registry changes."""

import argparse
import hashlib
import json
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

from owner_attestation import canonical
from owner_rehearsal_gate import require, unique_fields, verify_signature
from retained_bridge_release import (
    CONFIG,
    CONTROL_REV,
    OBSERVER_DOMAIN,
    PACKAGE,
    parse,
    verify_host_observation,
    verify_package_inventory,
)

HOST_DOMAIN = b"Hookstride historical serving observation v1\x00"


def observer_document(
    bundle,
    host_signature,
    host_key,
    host_pin,
    source,
    host_fingerprint,
    inventory,
    now,
    observer_actor,
    challenge,
    enrollment_sha256,
):
    verify_host_observation(bundle, source, host_fingerprint, now)
    verify_signature(bundle["evidence"], host_signature, HOST_DOMAIN, host_key, host_pin)
    require(set(inventory) == {"inventory", "actor", "anonymous_denied", "acl_verified"})
    require(inventory["actor"] == observer_actor and observer_actor.casefold() != "quarj0")
    import re

    require(
        re.fullmatch(r"[a-f0-9]{64}", challenge)
        and re.fullmatch(r"[a-f0-9]{64}", enrollment_sha256)
    )
    require(inventory["anonymous_denied"] is True)
    # Access ACL requires separately observed owner/admin confirmation; API
    # explicitly does not assert this. CLI confirmation is required below.
    inventory_hash = verify_package_inventory(inventory["inventory"])
    return {
        "kind": "retained-bridge-publication-observer-v1",
        "source_revision": source,
        "control_revision": CONTROL_REV,
        "config": CONFIG,
        "host_observation": bundle,
        "host_signature_hex": host_signature.hex(),
        "host_key_pin": host_pin,
        "observer_actor": observer_actor,
        "nonce": challenge,
        "publication_enrollment_sha256": enrollment_sha256,
        "inventory_sha256": inventory_hash,
        "anonymous_denied": True,
        "private_acl_reviewed": True,
        "issued_at": now.isoformat(),
    }


def owner_document(
    observer_raw, observer_signature, observer_key, observer_pin, source, challenge, now
):
    from datetime import timedelta

    from owner_rehearsal_gate import fresh

    observer = parse(observer_raw)
    verify_signature(observer, observer_signature, OBSERVER_DOMAIN, observer_key, observer_pin)
    require(observer["kind"] == "retained-bridge-publication-observer-v1")
    require(
        observer["source_revision"] == source
        and observer["control_revision"] == CONTROL_REV
        and observer["config"] == CONFIG
    )
    import re

    require(re.fullmatch(r"[a-f0-9]{64}", challenge) and observer["nonce"] == challenge)
    fresh(observer["issued_at"], now, timedelta(minutes=15))
    return {
        "kind": "retained-bridge-publication-owner-review-v1",
        "nonce": challenge,
        "source_revision": source,
        "control_revision": CONTROL_REV,
        "config": CONFIG,
        "package": PACKAGE,
        "new_tag": f"owner-bridge-{int(now.timestamp())}-{secrets.randbelow(10**24):024d}",
        "observer_sha256": hashlib.sha256(observer_raw).hexdigest(),
        "publication_enrollment_sha256": observer["publication_enrollment_sha256"],
        "issued_at": now.isoformat(),
    }


def load(path, maximum=64 * 1024):
    require(path.resolve(strict=True) == path)
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    require(0 < len(data) <= maximum)
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    o = sub.add_parser("observer")
    for arg in ("host-bundle", "host-signature", "inventory"):
        o.add_argument("--" + arg, type=Path, required=True)
    for arg in (
        "host-key-hex",
        "host-key-pin",
        "host-fingerprint",
        "source",
        "confirm",
        "observer-actor",
        "challenge",
        "enrollment-sha256",
    ):
        o.add_argument("--" + arg, required=True)
    a = sub.add_parser("owner")
    for arg in ("observer", "observer-signature"):
        a.add_argument("--" + arg, type=Path, required=True)
    for arg in ("observer-key-hex", "observer-key-pin", "source", "challenge", "confirm"):
        a.add_argument("--" + arg, required=True)
    args = p.parse_args()
    now = datetime.now(UTC)
    try:
        if args.action == "observer":
            require(args.confirm == "independently-reviewed-private-acl-and-host-proof")
            doc = observer_document(
                json.loads(load(args.host_bundle), object_pairs_hook=unique_fields),
                load(args.host_signature, 64),
                bytes.fromhex(args.host_key_hex),
                args.host_key_pin,
                args.source,
                args.host_fingerprint,
                json.loads(load(args.inventory), object_pairs_hook=unique_fields),
                now,
                args.observer_actor,
                args.challenge,
                args.enrollment_sha256,
            )
        else:
            require(args.confirm == "owner-reviewed-publication-plan-only")
            doc = owner_document(
                load(args.observer),
                load(args.observer_signature, 64),
                bytes.fromhex(args.observer_key_hex),
                args.observer_key_pin,
                args.source,
                args.challenge,
                now,
            )
        sys.stdout.buffer.write(canonical(doc))
    except (OSError, ValueError, TypeError, KeyError):
        print("Canonical publication document composition refused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
