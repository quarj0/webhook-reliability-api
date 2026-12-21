"""Scoped mTLS publication from one commissioned fleet snapshot.

A required destination is sticky even with disabled commissioning, expired
credentials, or failed publication. It is never projected as ordinary HTTP.
"""

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

from django.utils import timezone
from psycopg import sql

from apps.destinations.inbound_mtls_projection import (
    BoundMTLSProjection,
    read_inbound_mtls_projection,
    sync_inbound_mtls_bindings,
)
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.destinations.mtls_projection import PROJECTION_LIFETIME, seal_mtls_projection


@dataclass(frozen=True)
class RequiredMTLSDelivery:
    destination: UUID
    generation: UUID
    ciphertext: bytes = field(default=b"", repr=False)
    expires_at: datetime | None = None
    replay_policy: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class MTLSConfiguration:
    workspace: UUID | None = None
    project: UUID | None = None
    required: tuple[RequiredMTLSDelivery, ...] = ()
    inbound_runtime: bool = False
    inbound: tuple[BoundMTLSProjection, ...] = ()


def staging_mtls_enabled():
    return os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS") == "1"


def mtls_snapshot(project, active_destinations, ordinary_configs, delivery_key, *, fleet):
    now = timezone.now()
    grant = ProjectMTLSEntitlement.objects.filter(
        project_id=project.pk,
        account_id=project.account_id,
        environment=project.environment,
    ).first()
    commissioned = fleet and staging_mtls_enabled() and project.django_admission_epoch is not None
    # A runtime-inbound setting remains persisted during expiry/revocation so
    # the publisher can revoke prior bindings, rather than forgetting them.
    inbound_runtime = bool(commissioned and grant and grant.runtime_inbound)
    inbound = read_inbound_mtls_projection(project, now=now) if inbound_runtime else ()
    credentials = EndpointMTLSCredential.objects.filter(
        endpoint__project_id=project.pk,
        required_at__isnull=False,
    ).select_related("endpoint")
    ordinary = dict(ordinary_configs)
    destinations = {endpoint.pk: endpoint for endpoint in active_destinations}
    required = []
    for credential in credentials:
        record = RequiredMTLSDelivery(credential.endpoint_id, credential.generation)
        endpoint = destinations.get(credential.endpoint_id)
        if (
            commissioned
            and grant
            and grant.runtime_outbound
            and endpoint
            and credential.endpoint_id in ordinary
        ):
            try:
                ciphertext, policy = seal_mtls_projection(
                    endpoint,
                    credential,
                    grant,
                    ordinary[credential.endpoint_id],
                    delivery_key,
                    now=now,
                )
                expiry = datetime.fromtimestamp(
                    min(
                        int(now.timestamp()) + PROJECTION_LIFETIME,
                        int(grant.expires_at.timestamp()),
                        int(credential.valid_until.timestamp()),
                    ),
                    UTC,
                )
                record = RequiredMTLSDelivery(
                    credential.endpoint_id,
                    credential.generation,
                    ciphertext,
                    expiry,
                    policy,
                )
            except ValueError:
                # Keep the marker but publish no usable material.
                pass
        required.append(record)
    return MTLSConfiguration(
        project.account_id, project.pk, tuple(required), inbound_runtime, inbound
    )


def publish_mtls_snapshot(cursor, config, *, publisher_login):
    """Called only in the already serialized owner transaction on staging.

    SET LOCAL ROLE narrows the owner session to the separately commissioned
    function-only role for this operation. Neither a foreign project nor a
    forged ordinary publication can pass the independently scoped DB grant.
    """
    if not config.inbound_runtime and not config.required:
        return
    if not staging_mtls_enabled() or not publisher_login:
        raise ValueError("Scoped mTLS publisher is not commissioned.")
    cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(publisher_login)))
    try:
        for record in config.required:
            if record.ciphertext:
                cursor.execute(
                    "SELECT hookstride_data.publish_mtls_delivery_projection(%s,%s,%s,%s,%s,%s,%s)",
                    (
                        config.project,
                        config.workspace,
                        record.destination,
                        record.generation,
                        record.ciphertext,
                        record.expires_at,
                        record.replay_policy or None,
                    ),
                )
            else:
                cursor.execute(
                    "SELECT hookstride_data.tombstone_required_mtls_delivery(%s,%s,%s,%s)",
                    (config.project, config.workspace, record.destination, record.generation),
                )
            if cursor.fetchone() != (True,):
                raise ValueError(
                    "mTLS destination projection does not match exact runtime authority."
                )
        if config.inbound_runtime:
            # The snapshot is already authoritative; do not reread Django
            # after the ordinary API key sweep in the Go transaction.
            project = SimpleNamespace(pk=config.project, account_id=config.workspace)
            sync_inbound_mtls_bindings(
                cursor, project, now=timezone.now(), projections=config.inbound
            )
    except Exception:
        # The enclosing Go transaction rolls back SET LOCAL ROLE on errors.
        raise
    else:
        cursor.execute("RESET ROLE")
