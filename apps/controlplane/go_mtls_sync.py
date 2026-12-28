"""Scoped mTLS publication from one commissioned fleet snapshot.

A required destination is sticky even with disabled commissioning, expired
credentials, or failed publication. It is never projected as ordinary HTTP.
"""

import os
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

from django.utils import timezone
from psycopg import sql

from apps.destinations.inbound_mtls_projection import (
    BoundMTLSProjection,
    read_inbound_mtls_projection,
    sync_inbound_mtls_bindings,
)
from apps.destinations.models import (
    EndpointMTLSCredential,
    InboundMTLSCredential,
    ProjectMTLSEntitlement,
)
from apps.destinations.mtls_entitlement import mtls_authorities, mtls_contract
from apps.destinations.mtls_projection import (
    PROJECTION_LIFETIME,
    historical_funded_mtls_authority,
    seal_historical_funded_mtls_projection,
    seal_mtls_projection,
)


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
    contract_expires_at: datetime | None = None


def staging_mtls_enabled():
    return bool(os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN"))


def mtls_snapshot(
    project, active_destinations, ordinary_configs, delivery_key, *, fleet, authority_deadline=None,
    versioned_plan=None
):
    now = timezone.now()
    authorities = mtls_authorities(project, now=now)
    runtime = ProjectMTLSEntitlement.objects.filter(
        project_id=project.pk,
        account_id=project.account_id,
        environment=project.environment,
    ).first()
    # A versioned paid plan is derived from exact source/target authority
    # by the owner fleet transaction. Legacy staging behavior is unchanged.
    versioned = versioned_plan is not None
    commissioned = (
        fleet and project.django_admission_epoch is not None
        and (versioned_plan in {"flex", "team", "custom"} if versioned else staging_mtls_enabled())
    )
    historical = versioned and fleet and project.django_admission_epoch is not None
    # A runtime-inbound setting remains persisted during expiry/revocation so
    # the publisher can revoke prior bindings, rather than forgetting them.
    inbound_runtime = bool(
        commissioned
        and not versioned  # inbound versioned listener has its own authority
        and (
            bool(authorities)
            or (runtime and runtime.runtime_inbound)
            or InboundMTLSCredential.objects.filter(project=project).exists()
        )
    )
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
        grant = mtls_contract(project, credential=credential, authorities=authorities)
        funded = None
        if historical and endpoint and (not commissioned or grant is None):
            funded = historical_funded_mtls_authority(endpoint, credential)
        if ((commissioned and grant) or funded) and endpoint and credential.endpoint_id in ordinary:
            try:
                if funded:
                    grant = funded
                    deadline = funded.valid_until
                    ciphertext, policy = seal_historical_funded_mtls_projection(
                        endpoint, credential, funded, ordinary[credential.endpoint_id],
                        delivery_key, now=now,
                    )
                else:
                    deadline = authority_deadline
                    ciphertext, policy = seal_mtls_projection(
                        endpoint, credential, grant, ordinary[credential.endpoint_id],
                        delivery_key, now=now, authority_deadline=deadline,
                    )
                expiry = datetime.fromtimestamp(
                    min(
                        int(now.timestamp()) + PROJECTION_LIFETIME,
                        int(grant.valid_until.timestamp()),
                        int(credential.valid_until.timestamp()),
                        (
                            int(deadline.timestamp())
                            if deadline
                            else int(now.timestamp()) + PROJECTION_LIFETIME
                        ),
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
        project.account_id,
        project.pk,
        tuple(required),
        inbound_runtime,
        inbound,
        max(grant.valid_until for grant in authorities) if commissioned and authorities else None,
    )


# An already authorized owner fleet transaction provisions exact scope rows
# automatically from the canonical agreement. The restricted publisher
# cannot create/edit these rows or choose additional tenants.
_PUBLISH = (
    "publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)",
    "tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)",
    "publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)",
    "revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])",
)
_PROOF = "lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)"
_WORKER_PROOF = "verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea)"


def _role_can_execute(cursor, login, procedures, *, restricted=False):
    if not login:
        return False
    cursor.execute(
        """SELECT r.oid, NOT r.rolsuper AND NOT r.rolbypassrls
           AND NOT r.rolcreaterole AND NOT r.rolcreatedb AND NOT r.rolreplication
           AND (NOT %s OR NOT EXISTS (
               SELECT 1 FROM unnest(ARRAY[
                 'hookstride_data.mtls_runtime_authority','hookstride_data.destination_delivery',
                 'hookstride_data.inbound_mtls_keys','hookstride_data.api_keys'
               ]) AS protected(name)
               WHERE has_table_privilege(r.oid, protected.name,
                   'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
           ))
           FROM pg_roles r WHERE r.rolname=%s""",
        (restricted, login),
    )
    role = cursor.fetchone()
    if not role or not role[1]:
        return False
    cursor.execute(
        """SELECT COALESCE(bool_and(COALESCE(
                 has_function_privilege(%s, to_regprocedure(p), 'EXECUTE'),false)),false)
           FROM unnest(%s::text[]) p""",
        (role[0], [f"hookstride_data.{name}" for name in procedures]),
    )
    return cursor.fetchone() == (True,)


def commission_mtls_scope(
    cursor,
    config,
    *,
    publisher_login,
    worker_login,
    allocation_expires_at,
    listener_login=None,
    writer_login=None,
):
    """Owner-only automatic stage scope. No GRANT or client credential creation.

    The existing fleet transaction has verified the target identity, canonical
    project, workspace, allocation and worker role before this call. Never renew
    an authority without a current canonical commercial agreement.
    """
    if not config.project or not config.workspace:
        return None
    now = timezone.now()
    publisher_ready = publisher_login != worker_login and _role_can_execute(
        cursor, publisher_login, _PUBLISH, restricted=True
    )
    if publisher_ready:
        cursor.execute(
            "SELECT pg_has_role(current_user, to_regrole(%s), 'SET')", (publisher_login,)
        )
        publisher_ready = cursor.fetchone() == (True,)
    expires = (
        min(config.contract_expires_at, allocation_expires_at, now + timedelta(minutes=5))
        if config.contract_expires_at
        else now
    )
    if not publisher_ready or expires <= now:
        # Disable any previously issued exact authority immediately. The
        # unchanged ordinary key sweep also revokes prior synthetic keys.
        cursor.execute(
            """UPDATE hookstride_data.mtls_runtime_authority
               SET expires_at=LEAST(expires_at, statement_timestamp()),
                   inbound_enabled=false, outbound_enabled=false
               WHERE project_id=%s AND workspace_id=%s
               RETURNING publisher_login=to_regrole(%s)::oid""",
            (config.project, config.workspace, publisher_login),
        )
        previous = cursor.fetchone()
        if not publisher_ready or previous != (True,):
            return None
        return replace(
            config,
            # A temporary allocation/readiness lapse is not credential revocation.
            # Only loss of the canonical agreement is authoritative absence.
            inbound_runtime=config.inbound_runtime and config.contract_expires_at is None,
            inbound=(),
            required=tuple(
                RequiredMTLSDelivery(record.destination, record.generation)
                for record in config.required
            ),
        )
    outbound = _role_can_execute(cursor, worker_login, (_WORKER_PROOF,))
    inbound = (
        listener_login
        and writer_login
        and len({publisher_login, listener_login, writer_login}) == 3
        and _role_can_execute(cursor, listener_login, (_PROOF,), restricted=True)
        and _role_can_execute(cursor, writer_login, (_PROOF,))
    )
    if inbound and any(binding.expires_at <= now for binding in config.inbound):
        inbound = False
    if inbound:
        cursor.execute(
            """SELECT NOT has_table_privilege(to_regrole(%s), 'hookstride_data.api_keys', 'SELECT')
               AND NOT has_table_privilege(to_regrole(%s),
                   'hookstride_data.inbound_mtls_keys', 'SELECT')""",
            (listener_login, listener_login),
        )
        inbound = cursor.fetchone() == (True,)
    cursor.execute(
        """INSERT INTO hookstride_data.mtls_runtime_authority(
               project_id,workspace_id,publisher_login,worker_login,listener_login,ingress_writer_login,
               inbound_enabled,outbound_enabled,expires_at)
           SELECT p.id,w.workspace_id,to_regrole(%s)::oid,to_regrole(%s)::oid,
                  to_regrole(%s)::oid,to_regrole(%s)::oid,%s,%s,%s
           FROM hookstride_data.projects p
           JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
           WHERE p.id=%s AND w.workspace_id=%s AND p.active AND p.environment='production'
             AND p.delivery_authority_login=to_regrole(%s)::oid
             AND p.config_expires_at>statement_timestamp()
           ON CONFLICT(project_id) DO UPDATE SET publisher_login=EXCLUDED.publisher_login,
             worker_login=EXCLUDED.worker_login,listener_login=EXCLUDED.listener_login,
             ingress_writer_login=EXCLUDED.ingress_writer_login,inbound_enabled=EXCLUDED.inbound_enabled,
             outbound_enabled=EXCLUDED.outbound_enabled,expires_at=EXCLUDED.expires_at
           WHERE mtls_runtime_authority.workspace_id=EXCLUDED.workspace_id
           RETURNING project_id""",
        (
            publisher_login,
            worker_login,
            listener_login if inbound else None,
            writer_login if inbound else None,
            bool(inbound),
            bool(outbound),
            expires,
            config.project,
            config.workspace,
            worker_login,
        ),
    )
    if cursor.fetchone() != (config.project,):
        return None
    # Bound expiry to the verified authority and its allocation before any
    # restricted publisher call; no usable ciphertext if authority is stale.
    required = tuple(
        record
        if outbound and record.expires_at and record.expires_at <= expires
        else RequiredMTLSDelivery(record.destination, record.generation)
        for record in config.required
    )
    # Clamp rather than omit a still-valid credential at allocation rollover.
    # Omission in an active publication would permanently revoke its token.
    bindings = tuple(
        replace(binding, expires_at=min(binding.expires_at, expires))
        for binding in config.inbound
        if inbound
    )
    return replace(
        config,
        required=required,
        inbound=bindings,
        inbound_runtime=config.inbound_runtime and bool(inbound),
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
