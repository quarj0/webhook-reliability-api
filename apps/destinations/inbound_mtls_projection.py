"""Dormant bounded projector: distinct token audience, exact scope, short TTL."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from apps.destinations.models import InboundMTLSCredential
from apps.destinations.mtls_entitlement import authority_filter, mtls_authorities, mtls_contract
from apps.webhooks.models import Project


@dataclass(frozen=True)
class BoundMTLSProjection:
    external_digest: bytes = field(repr=False)
    internal_digest: bytes = field(repr=False)
    certificate_fingerprint: bytes
    workspace: UUID
    project: UUID
    environment: str
    generation: UUID
    expires_at: datetime


def read_inbound_mtls_projection(project, *, now):
    """Read from the existing trusted configuration snapshot, no live writes."""
    if (
        not project.is_active
        or not project.account.is_active
        or project.environment != Project.Environment.PRODUCTION
    ):
        return ()
    authorities = mtls_authorities(project, now=now)
    if not authorities:
        return ()
    rows = list(
        InboundMTLSCredential.objects.filter(
            authority_filter(authorities),
            account_id=project.account_id,
            project_id=project.pk,
            environment=project.environment,
            revoked_at__isnull=True,
            expires_at__gt=now,
            certificate_expires_at__gt=now,
        ).order_by("id")[:11]
    )
    if len(rows) > 10:
        raise ValueError("Inbound mTLS credential capacity exceeded.")
    result = []
    for credential in rows:
        grant = mtls_contract(project, credential=credential, authorities=authorities)
        if grant is None:
            raise ValueError("Invalid inbound mTLS authority binding.")
        try:
            digests = tuple(
                bytes.fromhex(value)
                for value in (
                    credential.external_digest,
                    credential.internal_digest,
                    credential.certificate_fingerprint,
                )
            )
            if any(len(value) != 32 for value in digests) or digests[0] == digests[1]:
                raise ValueError
        except ValueError:
            raise ValueError("Invalid inbound mTLS credential metadata.") from None
        result.append(
            BoundMTLSProjection(
                *digests,
                project.account_id,
                project.pk,
                project.environment,
                credential.generation,
                min(
                    now + timedelta(minutes=2),
                    grant.valid_until,
                    credential.expires_at,
                    credential.certificate_expires_at,
                ),
            )
        )
    return tuple(result)


def sync_inbound_mtls_bindings(cursor, project, *, now, projections=None):
    """Execute-only publication inside existing trusted fleet transaction.

    The trusted owner fleet transaction commissions the exact current
    canonical-plan scope and coordinates synthetic key revocation.
    """
    if projections is None:
        projections = read_inbound_mtls_projection(project, now=now)
    for grant in projections:
        cursor.execute(
            "SELECT hookstride_data.publish_inbound_mtls_binding(%s,%s,%s,%s,%s,%s,%s)",
            (
                grant.project,
                grant.workspace,
                grant.external_digest,
                grant.internal_digest,
                grant.certificate_fingerprint,
                grant.generation,
                grant.expires_at,
            ),
        )
        if cursor.fetchone() != (True,):
            raise ValueError("Inbound mTLS projection does not match runtime scope.")
    cursor.execute(
        "SELECT hookstride_data.revoke_missing_inbound_mtls_bindings(%s,%s,%s::bytea[])",
        (project.pk, project.account_id, [grant.external_digest for grant in projections]),
    )
    if cursor.fetchone() != (True,):
        raise ValueError("Inbound mTLS revocation does not match runtime scope.")
