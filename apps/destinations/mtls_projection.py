"""Dormant, scoped v4 credentials for the Go delivery publisher.

Wrap the existing authenticated delivery configuration, not its individual
signing fields. This preserves the independently evolving signing protocol
and payload contract. The future publisher must also persist a no-downgrade
runtime authority; this helper alone does not commission delivery.
"""

import base64
import hashlib
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.views.decorators.debug import sensitive_variables

from apps.destinations.mtls_credentials import (
    INVALID_CREDENTIAL,
    decrypt_client_identity,
    receiver_url_digest,
    require_https_receiver,
    validate_client_identity,
)
from apps.destinations.mtls_entitlement import (
    PaidMTLSAuthority,
    VersionedPaidMTLSAuthority,
    mtls_contract,
)
from apps.webhooks.models import Endpoint, Project

MAX_INNER_BYTES = 64 * 1024
MAX_OUTER_BYTES = 256 * 1024
PROJECTION_LIFETIME = 300


def _aad(version, project, destination):
    return f"hookstride:go-destination:{version}:{project}:{destination}".encode("ascii")


def _bound_replay_policy(key, project, destination, generation, policy):
    if not policy:
        return b""
    identity = f"hookstride:auto-replay:mtls-v4:{project}:{destination}:{generation}:{policy.hex()}"
    return hmac.digest(key, identity.encode("ascii"), hashlib.sha256)


@sensitive_variables("inner_config", "raw", "material", "config", "key")
def seal_mtls_projection(
    endpoint, credential, entitlement, inner_config, key, *, now, authority_deadline=None
):
    project = endpoint.project
    # Re-resolve the exact live authority: never trust a stale/forged snapshot
    # object, even if its commercial deadline appears to be in the future.
    current = mtls_contract(project, credential=credential, now=now)
    if (
        current is None
        or current != entitlement
        or current.valid_until != entitlement.valid_until
        or (
            not isinstance(entitlement, (PaidMTLSAuthority, VersionedPaidMTLSAuthority))
            and (
                entitlement.status != entitlement.Status.APPROVED
                or entitlement.approved_at > now
                or entitlement.valid_from > now
            )
        )
    ):
        raise ValueError(INVALID_CREDENTIAL)
    if (
        len(key) != 32
        or not 29 <= len(inner_config) <= MAX_INNER_BYTES
        or not project.is_active
        or not project.account.is_active
        or project.environment != Project.Environment.PRODUCTION
        or not endpoint.is_active
        or endpoint.transport != Endpoint.Transport.HTTP
        or entitlement.workspace_id != project.account_id
        or entitlement.valid_until <= now
        or credential.endpoint_id != endpoint.pk
        or credential.revoked_at is not None
        or credential.receiver_url_digest != receiver_url_digest(endpoint.url)
        or not credential.valid_from <= now < min(credential.valid_until, entitlement.valid_until)
    ):
        raise ValueError(INVALID_CREDENTIAL)

    require_https_receiver(endpoint.url)
    cipher = AESGCM(key)
    for version in ("v1", "v2", "v3"):
        try:
            raw = cipher.decrypt(
                inner_config[:12],
                inner_config[12:],
                _aad(version, project.pk, endpoint.pk),
            )
            break
        except InvalidTag:
            continue
    else:
        raise ValueError(INVALID_CREDENTIAL)
    try:
        inner = json.loads(raw)
        inner_policy = bytes.fromhex(inner.get("auto_replay_policy", ""))
        if inner["url"] != endpoint.url or len(inner_policy) not in (0, 32):
            raise ValueError
        material = decrypt_client_identity(endpoint, credential)
        metadata = validate_client_identity(**material, now=now)
        if (
            metadata.fingerprint != credential.certificate_fingerprint
            or metadata.valid_until != credential.valid_until
            or metadata.valid_from != credential.valid_from
        ):
            raise ValueError
    except AttributeError, TypeError, KeyError, ValueError:
        raise ValueError(INVALID_CREDENTIAL) from None

    issued = int(now.timestamp())
    expires = min(
        issued + PROJECTION_LIFETIME,
        int(credential.valid_until.timestamp()),
        int(entitlement.valid_until.timestamp()),
        int(authority_deadline.timestamp()) if authority_deadline else issued + PROJECTION_LIFETIME,
    )
    if expires <= issued:
        raise ValueError(INVALID_CREDENTIAL)
    policy = _bound_replay_policy(
        key,
        project.pk,
        endpoint.pk,
        credential.generation,
        inner_policy,
    )
    config = {
        "workspace": str(project.account_id),
        "project": str(project.pk),
        "destination": str(endpoint.pk),
        "environment": project.environment,
        "generation": str(credential.generation),
        "receiver_url_digest": credential.receiver_url_digest,
        "certificate_fingerprint": credential.certificate_fingerprint,
        "issued_at": issued,
        "expires_at": expires,
        "delivery": base64.b64encode(inner_config).decode("ascii"),
        "auto_replay_policy": policy.hex(),
        **material,
    }
    nonce = os.urandom(12)
    blob = nonce + cipher.encrypt(
        nonce,
        json.dumps(config, separators=(",", ":")).encode(),
        _aad("v4", project.pk, endpoint.pk),
    )
    if len(blob) > MAX_OUTER_BYTES:
        raise ValueError(INVALID_CREDENTIAL)
    return blob, policy
