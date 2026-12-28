"""Bounded non-event mTLS edge and exact project projection readiness proof."""

import base64
import json
import re
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
from asgiref.sync import async_to_sync
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.billing.models import (
    CustomWorkspacePeriod,
    EventPlanFreePeriod,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.destinations.inbound_mtls_issuer import _b64, issuer_authorizer
from apps.destinations.models import InboundMTLSCredential
from apps.destinations.mtls_entitlement import authority_filter, mtls_authorities

EDGE_DIRECTORY = Path("/run/mtls-readiness")
EDGE_HOST = "mtls-dev.hookstride.com"
EDGE_PORT = 8443
EDGE_DOMAIN = b"hookstride:mtls-edge-attestation:v1\x00"
EDGE_VERSION = "hookstride.mtls-edge.v1"
PRIVATE_DOMAIN = b"hookstride:mtls-readiness:v1\x00"
RECEIPT_DOMAIN = b"hookstride:mtls-readiness-receipt:v1\x00"
PRIVATE_URL = "http://hookstride-mtls-readiness:8095/private/v1/mtls-readiness"
VERSIONED_URL = "http://hookstride-mtls-readiness:8095/private/v2/mtls-readiness"
VERSIONED_DOMAIN = b"hookstride:mtls-readiness:v2\x00"
VERSIONED_RECEIPT = b"hookstride:mtls-readiness-receipt:v2\x00"
HEX = re.compile(r"[a-f0-9]{64}\Z")


def _bounded_file(path, limit):
    with path.open("rb") as file:
        value = file.read(limit + 1)
    if len(value) > limit:
        raise ValueError
    return value


def _decode(value, size):
    if not isinstance(value, str) or len(value) > size * 2:
        raise ValueError
    raw = value.encode("ascii")
    decoded = base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True)
    if len(decoded) > size or _b64(decoded) != value:
        raise ValueError
    return decoded


def _canonical(value):
    return json.dumps(
        value, separators=(",", ":"), sort_keys=True, ensure_ascii=True,
    ).encode("ascii")


def verified_edge_lease(*, now=None):
    """Only the independently provisioned operator verifier can attest the edge."""
    now = int((now or timezone.now()).timestamp())
    verifier = _decode(
        _bounded_file(EDGE_DIRECTORY / "attestor-verifier", 128).decode().strip(), 32,
    )
    lease = json.loads(_bounded_file(EDGE_DIRECTORY / "edge-attestation.json", 4096))
    if not isinstance(lease, dict) or set(lease) != {"payload", "signature"}:
        raise ValueError
    payload = _decode(lease["payload"], 1024)
    signature = _decode(lease["signature"], 64)
    Ed25519PublicKey.from_public_bytes(verifier).verify(signature, EDGE_DOMAIN + payload)
    value = json.loads(payload)
    if (
        not isinstance(value, dict)
        or set(value) != {
            "checked_at", "expires_at", "host", "port", "instance", "version",
            "ordinary_origin_sha256", "direct_origin_denied",
        }
        or payload != _canonical(value)
        or value["version"] != EDGE_VERSION
        or value["host"] != EDGE_HOST
        or type(value["port"]) is not int or value["port"] != EDGE_PORT
        or value["direct_origin_denied"] is not True
        or not isinstance(value["ordinary_origin_sha256"], str)
        or not HEX.fullmatch(value["ordinary_origin_sha256"])
        or not isinstance(value["instance"], str) or not HEX.fullmatch(value["instance"])
        or type(value["checked_at"]) is not int
        or type(value["expires_at"]) is not int
        or value["checked_at"] > now + 2
        or value["expires_at"] <= now
        or value["expires_at"] > value["checked_at"] + 120
    ):
        raise ValueError
    return value


def readiness_scope(project, *, now=None):
    """Read only one exact current Production Go allocation and active bindings."""
    now = now or timezone.now()
    authorities = mtls_authorities(project, now=now)
    if not authorities or not project.django_admission_epoch:
        return None
    versioned = (
        EventPlanPurchase.objects.filter(
            workspace_id=project.account_id, activated_at__isnull=False,
        ).exists()
        or EventPlanFreePeriod.objects.filter(workspace_id=project.account_id).exists()
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=project.account_id, starts_at__isnull=False,
        ).exists()
    )
    if versioned:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    """SELECT target_id,runtime_manifest_digest,config_generation,authority_sha256
                       FROM hookstride_data.versioned_mtls_source_readiness_scope(%s,%s,%s)""",
                    (project.pk, project.account_id, project.django_admission_epoch),
                )
                candidates = cursor.fetchall()
        except DatabaseError:
            return None
        if len(candidates) != 1:
            return None
        target, manifest, generation, evidence = candidates[0]
        if (
            not isinstance(manifest, str) or not HEX.fullmatch(manifest)
            or not isinstance(evidence, str) or not HEX.fullmatch(evidence)
            or type(generation) is not int or generation <= 0
        ):
            return None
        authority_scope = {
            "authority_sha256": evidence, "config_generation": generation,
            "manifest": manifest, "target": str(target),
        }
    else:
        allocations = list(WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id, target_id__isnull=False,
            expires_at__gt=now, consumed__isnull=True, refund_seal_requested_at__isnull=True,
        ).order_by("id")[:2])
        if (
            len(allocations) != 1 or not isinstance(allocations[0].project_ids, list)
            or str(project.pk) not in allocations[0].project_ids
        ):
            return None
        allocation = allocations[0]
        authority_scope = {
            "allocation": str(allocation.pk), "allocation_epoch": allocation.epoch,
            "target": str(allocation.target_id),
        }
    rows = list(InboundMTLSCredential.objects.filter(
        authority_filter(authorities), account_id=project.account_id, project_id=project.pk,
        environment=project.environment, revoked_at__isnull=True,
        expires_at__gt=now, certificate_expires_at__gt=now,
    ).order_by("generation")[:11])
    if len(rows) > 10:
        return None
    scope = {
        **authority_scope,
        "credentials": [
            {
                "certificate": row.certificate_fingerprint,
                "external": row.external_digest,
                "generation": str(row.generation),
                "internal": row.internal_digest,
            }
            for row in rows
        ],
        "handoff": str(project.django_admission_epoch),
        "project": str(project.pk),
        "workspace": str(project.account_id),
    }
    return scope, {str(row.generation): str(row.pk) for row in rows}


async def _exchange(body, signature, *, version=1):
    with anyio.fail_after(3):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(2.5, connect=0.7), follow_redirects=False, trust_env=False,
        ) as client:
            async with client.stream(
                "POST", VERSIONED_URL if version == 2 else PRIVATE_URL, content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hookstride-MTLS-Readiness-Signature": signature,
                },
            ) as reply:
                if (
                    reply.status_code != 200
                    or reply.headers.get_list("X-Hookstride-MTLS-Readiness") != [f"v{version}"]
                    or reply.headers.get_list("Content-Encoding") not in ([], ["identity"])
                ):
                    raise ValueError
                signatures = reply.headers.get_list("X-Hookstride-MTLS-Readiness-Receipt-Signature")
                if len(signatures) != 1:
                    raise ValueError
                raw = bytearray()
                async for chunk in reply.aiter_raw():
                    if len(raw) + len(chunk) > 8192:
                        raise ValueError
                    raw.extend(chunk)
                return bytes(raw), signatures[0]


def unavailable():
    # Non-event readiness is not a funded acceptance/receiver delivery witness.
    return {
        "edge_attested": False, "project_projected": False,
        "funded_delivery_verified": False, "credentials": [],
    }


def read_mtls_readiness(project):
    """Return a bounded observation, not permission or proof of funded delivery."""
    try:
        snapshot = readiness_scope(project)
        if snapshot is None:
            return unavailable(), None
        scope, ids = snapshot
        lease = verified_edge_lease()
        now = int(timezone.now().timestamp())
        body = _canonical({
            **scope, "issued_at": now, "expires_at": now + 15, "request_id": str(uuid4()),
        })
        versioned = "authority_sha256" in scope
        signature = _b64(issuer_authorizer().sign(
            (VERSIONED_DOMAIN if versioned else PRIVATE_DOMAIN) + body
        ))
        if versioned:
            raw, proof = async_to_sync(_exchange)(body, signature, version=2)
        else:
            raw, proof = async_to_sync(_exchange)(body, signature)
        # A signed command alone cannot authenticate a private HTTP reply.
        # The real external TLS probe attests this living process public key;
        # a different process or a replayed response to another request fails.
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(lease["instance"])).verify(
            _decode(proof, 64),
            (VERSIONED_RECEIPT if versioned else RECEIPT_DOMAIN) + sha256(body).digest() + raw,
        )
        receipt = json.loads(raw)
        if (
            not isinstance(receipt, dict)
            or set(receipt) != {
                "credentials", "expires_at", "instance", "project", "ready", "target", "workspace",
            }
            or raw != _canonical(receipt)
            or type(receipt["expires_at"]) is not int or receipt["expires_at"] != now + 15
            or receipt["expires_at"] <= int(timezone.now().timestamp())
            or receipt["target"] != scope["target"]
            or receipt["instance"] != lease["instance"]
            or receipt["project"] != scope["project"]
            or receipt["workspace"] != scope["workspace"]
            or type(receipt["ready"]) is not bool
            or not isinstance(receipt["credentials"], list)
            or len(receipt["credentials"]) != len(ids)
            or lease["expires_at"] <= int(timezone.now().timestamp())
        ):
            raise ValueError
        projected = []
        found = set()
        for row in receipt["credentials"]:
            if (
                not isinstance(row, dict) or set(row) != {"generation", "projected"}
                or not isinstance(row["generation"], str)
                or row["generation"] not in ids or row["generation"] in found
                or type(row["projected"]) is not bool or (row["projected"] and not receipt["ready"])
            ):
                raise ValueError
            found.add(row["generation"])
            projected.append({"id": ids[row["generation"]], "projected": row["projected"]})
        return {
            "edge_attested": True, "project_projected": receipt["ready"],
            "funded_delivery_verified": False, "credentials": projected,
        }, snapshot
    except (
        OSError, ValueError, TypeError, UnicodeError, TimeoutError, RecursionError,
        InvalidSignature, httpx.HTTPError,
    ):
        return unavailable(), None
