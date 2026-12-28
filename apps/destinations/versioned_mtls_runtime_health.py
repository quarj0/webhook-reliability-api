"""Exact signed non-event liveness of the versioned mTLS edge and both DB roles."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import anyio
import httpx
from asgiref.sync import async_to_sync
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.destinations.inbound_mtls_issuer import _b64, issuer_authorizer
from apps.destinations.inbound_mtls_readiness import HEX, _canonical, _decode, verified_edge_lease
from apps.destinations.models import VersionedMTLSRuntimeHealth

CONTRACT = "hookstride.mtls-runtime-readiness.v1"
DOMAIN = b"hookstride:mtls-runtime-readiness:v1\x00"
RECEIPT_DOMAIN = b"hookstride:mtls-runtime-readiness-receipt:v1\x00"
URL = "http://hookstride-mtls-readiness:8095/private/v2/mtls-runtime-readiness"


def validate_runtime_receipt(*, command, receipt, signature, target_id, manifest, edge, now):
    from hashlib import sha256

    if (
        not isinstance(command,bytes) or len(command)>1024
        or not isinstance(receipt,bytes) or len(receipt)>1024
        or not isinstance(signature,bytes) or len(signature)!=64
        or not isinstance(manifest,str) or not HEX.fullmatch(manifest)
    ):
        raise ValueError("Invalid mTLS runtime receipt")
    request=json.loads(command)
    response=json.loads(receipt)
    if (
        not isinstance(request,dict) or set(request)!={
            "contract","expires_at","instance","issued_at","manifest","request_id","target",
        }
        or not isinstance(response,dict) or set(response)!={
            "contract","instance","lease_until","manifest","observed_at","request_id","target",
        }
        or command!=_canonical(request) or receipt!=_canonical(response)
        or request["contract"]!=CONTRACT or response["contract"]!=CONTRACT
        or request["target"]!=str(target_id) or response["target"]!=str(target_id)
        or request["manifest"]!=manifest or response["manifest"]!=manifest
        or request["instance"]!=edge["instance"] or response["instance"]!=edge["instance"]
        or request["request_id"]!=response["request_id"]
        or str(UUID(request["request_id"]))!=request["request_id"]
        or UUID(request["request_id"]).int==0
        or any(type(request[key]) is not int for key in ("issued_at","expires_at"))
        or any(type(response[key]) is not int for key in ("observed_at","lease_until"))
        or not request["issued_at"]<=response["observed_at"]<request["expires_at"]
        or request["expires_at"]>request["issued_at"]+15
        or not response["observed_at"]<=now<response["lease_until"]
        or response["lease_until"]>response["observed_at"]+90
        or edge["expires_at"]<=now
    ):
        raise ValueError("Invalid mTLS runtime receipt scope")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(edge["instance"])).verify(
        signature,RECEIPT_DOMAIN+sha256(command).digest()+receipt,
    )
    return (
        datetime.fromtimestamp(response["observed_at"],tz=UTC),
        datetime.fromtimestamp(min(response["lease_until"],edge["expires_at"]),tz=UTC),
    )


async def _exchange_runtime(command, signature):
    with anyio.fail_after(3):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(2.5,connect=0.7),follow_redirects=False,trust_env=False,
        ) as client:
            async with client.stream(
                "POST",URL,content=command,
                headers={"Content-Type":"application/json",
                         "X-Hookstride-MTLS-Readiness-Signature":signature},
            ) as reply:
                if (
                    reply.status_code!=200
                    or reply.headers.get_list("X-Hookstride-MTLS-Readiness")!=["runtime-v1"]
                    or reply.headers.get_list("Content-Encoding") not in ([],["identity"])
                ):
                    raise ValueError("mTLS runtime readiness unavailable")
                proofs=reply.headers.get_list("X-Hookstride-MTLS-Readiness-Receipt-Signature")
                if len(proofs)!=1:
                    raise ValueError("mTLS runtime readiness proof unavailable")
                raw=bytearray()
                async for chunk in reply.aiter_raw():
                    if len(raw)+len(chunk)>1024:
                        raise ValueError("mTLS runtime readiness receipt too large")
                    raw.extend(chunk)
                return bytes(raw),_decode(proofs[0],64)


def refresh_mtls_runtime_health(target_id,manifest):
    if connection.vendor!="postgresql" or connection.in_atomic_block:
        return False
    try:
        target_id=UUID(str(target_id))
        if not target_id.int or not isinstance(manifest,str) or not HEX.fullmatch(manifest):
            return False
        edge=verified_edge_lease()
        issued=int(timezone.now().timestamp())
        command=_canonical({
            "contract":CONTRACT,"expires_at":issued+15,"instance":edge["instance"],
            "issued_at":issued,"manifest":manifest,"request_id":str(uuid4()),"target":str(target_id),
        })
        signature=_b64(issuer_authorizer().sign(DOMAIN+command))
        receipt,proof=async_to_sync(_exchange_runtime)(command,signature)
        # A fresh independent edge lease must still attest this same process.
        current=verified_edge_lease()
        observed,expires=validate_runtime_receipt(
            command=command,receipt=receipt,signature=proof,target_id=target_id,manifest=manifest,
            edge=current,now=int(timezone.now().timestamp()),
        )
        with transaction.atomic():
            prior=VersionedMTLSRuntimeHealth.objects.select_for_update().filter(pk=1).first()
            if prior is not None and prior.observed_at>=observed:
                return False
            VersionedMTLSRuntimeHealth.objects.update_or_create(pk=1,defaults={
                "target_id":target_id,"runtime_manifest_digest":manifest,"instance":current["instance"],
                "command":command,"receipt":receipt,"signature":proof,
                "observed_at":observed,"expires_at":expires,
            })
        return True
    except (
        OSError,ValueError,TypeError,KeyError,UnicodeError,TimeoutError,RecursionError,
        InvalidSignature,httpx.HTTPError,DatabaseError,
    ):
        return False


def verified_mtls_runtime_health(target_id,manifest):
    try:
        edge=verified_edge_lease()
        record=VersionedMTLSRuntimeHealth.objects.filter(
            pk=1,target_id=target_id,runtime_manifest_digest=manifest,
            instance=edge["instance"],expires_at__gt=timezone.now(),
        ).first()
        if record is None:
            return False
        observed,expires=validate_runtime_receipt(
            command=bytes(record.command),receipt=bytes(record.receipt),signature=bytes(record.signature),
            target_id=target_id,manifest=manifest,edge=edge,now=int(timezone.now().timestamp()),
        )
        # The operator can shorten or replace the independent edge lease,
        # but stored metadata may never extend the cryptographic lease.
        return record.observed_at==observed and record.expires_at<=expires
    except (
        OSError,ValueError,TypeError,KeyError,UnicodeError,TimeoutError,RecursionError,
        InvalidSignature,DatabaseError,
    ):
        return False
