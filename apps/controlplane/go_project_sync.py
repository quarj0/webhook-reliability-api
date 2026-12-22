import hashlib
import os
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from apps.api_keys.capabilities import scoped_go_digest, scoped_issuance_configured
from apps.api_keys.scopes import issuable_project_scopes
from apps.billing.workspace_entitlements import workspace_entitlement
from apps.controlplane.go_delivery_sync import seal_destinations, sync_destination_delivery
from apps.controlplane.go_history_key import sync_history_key
from apps.controlplane.go_inbound_sync import seal_managed_source_projection, sync_inbound_sources
from apps.controlplane.go_mtls_sync import MTLSConfiguration, mtls_snapshot
from apps.controlplane.models import ProjectSubscription
from apps.destinations.capabilities import go_destination_payload_available
from apps.destinations.models import DestinationDispatchPolicy, EndpointMTLSCredential
from apps.ingress.models import EndpointDeliveryContract
from apps.webhooks.models import APIKey, Endpoint, Project, UsageMonthly

PROJECT_UNAVAILABLE = "The Django project is missing or inactive."
ENVIRONMENT_UNAVAILABLE = "The project execution environment is not yet supported by Go."


@dataclass(frozen=True)
class IntakeConfiguration:
    disabled_reason: str | None = None
    limit: int | None = 0
    keys: tuple[tuple[bytes, datetime | None], ...] = ()
    destinations: tuple[tuple[UUID, str], ...] = ()
    polling_destinations: tuple[tuple[UUID, str], ...] = ()
    delivery: tuple[tuple[UUID, bytes], ...] = ()
    delivery_replay_policies: dict[UUID, bytes] = field(default_factory=dict)
    dispatch_policies: tuple = ()
    dispatch_receivers: tuple[tuple[UUID, bytes], ...] = ()
    inbound: tuple[tuple[UUID, bytes], ...] = ()
    inbound_revisions: dict[UUID, datetime] = field(default_factory=dict)
    trusted_reference_ids: frozenset[UUID] = frozenset()
    trusted_reference_inert_ids: frozenset[UUID] = frozenset()
    environment: str = Project.Environment.PRODUCTION
    key_scopes: dict[bytes, list[str] | None] = field(default_factory=dict)
    mtls: MTLSConfiguration = field(default_factory=MTLSConfiguration)


class ProjectSyncConflict(Exception):
    pass


def go_pilot_disabled_reason(project):
    project_id = project.pk
    if (
        ProjectSubscription.objects.filter(project_id=project_id)
        .exclude(plan_code="free")
        .exists()
    ):
        return "The Go pilot project has a paid plan."
    siblings = Project.objects.filter(account_id=project.account_id).exclude(id=project_id)
    if siblings.filter(is_active=True).exists():
        return "The Go pilot workspace has another active Django project."
    # Deactivation preserves metering and paid entitlements. An unused
    # archived project with only a Free record has neither.
    if UsageMonthly.objects.filter(project__in=siblings, events_ingested__gt=0).exists():
        return "An archived project in the Go pilot workspace has intake usage."
    if ProjectSubscription.objects.filter(
        project__in=siblings,
    ).exclude(plan_code="free").exists():
        return "An archived project in the Go pilot workspace has a paid plan."
    if UsageMonthly.objects.filter(project_id=project_id, events_ingested__gt=0).exists():
        return "This project has Django intake usage. Use a new staging project."

    return None


def read_configuration(
    project_id: UUID, delivery_key: bytes | None = None, inbound_key: bytes | None = None,
) -> IntakeConfiguration:
    with transaction.atomic(durable=True):
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '5s'")

        return read_locked_configuration(project_id, delivery_key, inbound_key)


def read_locked_configuration(
    project_id, delivery_key, inbound_key, *, fleet=False, mtls_authority_deadline=None,
):
    """Read within the caller's source transaction; a fleet grant supplies its own quota."""
    project = (
        Project.objects.filter(id=project_id, is_active=True, account__is_active=True)
        .only("account_id", "environment", "django_admission_epoch")
        .first()
    )
    if not project:
        return IntakeConfiguration(disabled_reason=PROJECT_UNAVAILABLE)
    if project.environment != Project.Environment.PRODUCTION:
        # Never project a Testing customer into Production accounting or keys.
        # Fleet commissioning also consumes this shared configuration reader.
        return IntakeConfiguration(disabled_reason=ENVIRONMENT_UNAVAILABLE)

    limit = None
    if not fleet:
        disabled_reason = go_pilot_disabled_reason(project)
        if disabled_reason is not None:
            return IntakeConfiguration(disabled_reason=disabled_reason)
        limit = workspace_entitlement(project).monthly_limit
        if limit is None:
            return IntakeConfiguration(
                disabled_reason="The Go pilot requires a finite workspace quota."
            )

    keys = (
        APIKey.objects.filter(project_id=project_id, is_active=True, revoked_at__isnull=True)
        .order_by("key_hash")
        .values_list("key_hash", "expires_at", "scopes")
    )
    destinations = Endpoint.objects.filter(project_id=project_id, is_active=True).order_by("id")
    invalid_digest = "The Django project has an invalid API key digest."
    try:
        rows = tuple((bytes.fromhex(digest), expiry, scopes) for digest, expiry, scopes in keys)
        active_keys = tuple((digest, expiry) for digest, expiry, _ in rows)
    except ValueError:
        return IntakeConfiguration(disabled_reason=invalid_digest)
    if any(len(digest) != 32 for digest, _ in active_keys):
        return IntakeConfiguration(disabled_reason=invalid_digest)
    key_scopes = {digest: scopes for digest, _, scopes in rows}
    if any(
        scopes is not None and not issuable_project_scopes(scopes)
        for scopes in key_scopes.values()
    ):
        return IntakeConfiguration(disabled_reason="The project has invalid API key scopes.")
    # Only the commissioned staging publisher may project event-scoped
    # credentials. Legacy/pilot and production deployments remain fenced.
    if any(scopes is not None for scopes in key_scopes.values()) and not (
        fleet and project.django_admission_epoch and scoped_issuance_configured()
    ):
        return IntakeConfiguration(
            disabled_reason="Scoped API keys require cross-stack authorization.",
        )
    polling_destinations = tuple(
        destinations.filter(transport=Endpoint.Transport.POLLING).values_list("id", "name")
    )
    if polling_destinations and not fleet:
        return IntakeConfiguration(disabled_reason="Polling requires a commissioned fleet.")
    destinations = destinations.filter(transport=Endpoint.Transport.HTTP)
    destination_rows = tuple(destinations.values_list("id", "name", "url"))
    destination_names = tuple((identifier, name) for identifier, name, _ in destination_rows)
    dispatch_policies = ()
    dispatch_receivers = ()
    if fleet and project.django_admission_epoch:
        dispatch_receivers = tuple(
            (identifier, hashlib.sha256(b"hookstride:retry-receiver:v1\0" + url.encode()).digest())
            for identifier, _, url in destination_rows
        )
        from rest_framework.exceptions import ValidationError as APIPolicyError

        from apps.destinations.dispatch_policy import parse_dispatch_policy

        rows = DestinationDispatchPolicy.objects.filter(
            endpoint__in=destinations,
        ).order_by("endpoint_id").values_list("endpoint_id", "revision", "desired")
        try:
            dispatch_policies = tuple(
                (destination_id, revision, parse_dispatch_policy(desired))
                for destination_id, revision, desired in rows
            )
        except APIPolicyError:
            return IntakeConfiguration(disabled_reason="A destination dispatch policy is invalid.")
    if delivery_key is None:
        return IntakeConfiguration(
            limit=limit,
            keys=active_keys,
            destinations=destination_names,
            polling_destinations=polling_destinations,
            environment=project.environment,
            key_scopes=key_scopes,
        )
    contracts = None
    if go_destination_payload_available(project) or (
        fleet and settings.WEBHOOK_INGRESS_ENABLED and settings.GO_PAYLOAD_CONTRACTS_ENABLED
    ):
        contracts = EndpointDeliveryContract.objects.in_bulk(
            destinations.values_list("id", flat=True),
        )
    from apps.destinations.auto_replay import (
        AUTO_REPLAY_PLANS,
        configured_auto_replay,
        replay_epochs,
    )

    # The fleet reader is the only publisher of customer Auto-Replay
    # policies. Commercial eligibility is derived uniformly from the
    # canonical workspace plan; global runtime commissioning is separate.
    plan = workspace_entitlement(project).plan
    selected = {}
    if fleet and os.environ.get("HOOKSTRIDE_GO_STAGING_AUTO_REPLAY") == "1":
        epochs = replay_epochs(destinations, available=plan in AUTO_REPLAY_PLANS)
        for endpoint in destinations:
            epoch = epochs.get(endpoint.pk)
            config = configured_auto_replay(endpoint, plan)
            if epoch is not None and config is not None:
                selected[endpoint.pk] = (
                    f"{epoch}:{config.trigger}:{config.max_replays_per_event}:{plan}"
                )
    # The restricted commissioned worker cannot execute legacy replay SQL.
    # Global readiness off, non-fleet pilot or rolled-back commissioning
    # publishes no recovery policy, never a weaker historical fallback.
    required = set(EndpointMTLSCredential.objects.filter(
        endpoint__project_id=project.pk, required_at__isnull=False,
    ).values_list("endpoint_id", flat=True))
    try:
        delivery, replay_policies = seal_destinations(
            project_id,
            destinations.exclude(pk__in=required).values_list(
                "id", "url", "signing_secret_ciphertext", "signing_protocol",
                "standard_signing_secret_ciphertext",
            ),
            delivery_key,
            contracts=contracts,
            auto_replay=selected,
        )
    except ValidationError as exc:
        return IntakeConfiguration(disabled_reason=exc.messages[0])
    required_configs = []
    # Invalid material or URL on a required destination must tombstone that
    # destination without blocking ordinary receivers in the same project.
    for endpoint in destinations.filter(pk__in=required):
        try:
            sealed, _ = seal_destinations(
                project_id, [(
                    endpoint.pk, endpoint.url, endpoint.signing_secret_ciphertext,
                    endpoint.signing_protocol, endpoint.standard_signing_secret_ciphertext,
                )],
                delivery_key, contracts=contracts, auto_replay=selected,
            )
            required_configs.extend(sealed)
        except ValidationError:
            continue
    mtls = mtls_snapshot(
        project, destinations, required_configs, delivery_key, fleet=fleet,
        authority_deadline=mtls_authority_deadline,
    )
    trusted_reference_ids = set()
    trusted_reference_inert_ids = set()
    inbound, revisions = (
        seal_managed_source_projection(
            project_id, inbound_key, fleet=fleet, trusted_reference_ids=trusted_reference_ids,
            trusted_reference_inert_ids=trusted_reference_inert_ids,
        )
        if inbound_key else ((), {})
    )
    return IntakeConfiguration(
        limit=limit,
        keys=active_keys,
        destinations=destination_names,
        polling_destinations=polling_destinations,
        delivery=delivery,
        delivery_replay_policies=replay_policies,
        dispatch_policies=dispatch_policies,
        dispatch_receivers=dispatch_receivers,
        inbound=inbound,
        inbound_revisions=revisions,
        trusted_reference_ids=frozenset(trusted_reference_ids),
        trusted_reference_inert_ids=frozenset(trusted_reference_inert_ids),
        mtls=mtls,
        environment=project.environment,
        key_scopes=key_scopes,
    )


def sync_project(
    target, project_id: UUID, delivery_key: bytes | None = None, history_key: bytes | None = None,
    inbound_key: bytes | None = None,
) -> IntakeConfiguration:
    with target.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute("SET LOCAL idle_in_transaction_session_timeout = '30s'")
        # Serialize refreshes before reading Django so old snapshots cannot
        # overwrite fresh ones. The key is dedicated to configuration sync.
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"hookstride-go-project-sync:{project_id}",),
        )
        cursor.execute(
            """SELECT 1 FROM hookstride_data.projects p
               WHERE id=%s AND (
                   to_jsonb(p)->>'delivery_authority_handoff_epoch' IS NOT NULL
                   OR to_jsonb(p)->>'paid_pending_allocation_id' IS NOT NULL
               ) FOR UPDATE""",
            (project_id,),
        )
        if cursor.fetchone() is not None:
            raise ProjectSyncConflict("Fleet ownership cannot use the legacy pilot publisher.")
        config = read_configuration(project_id, delivery_key, inbound_key)
        if config.disabled_reason:
            cursor.execute(
                """UPDATE hookstride_data.projects
                   SET active = false, config_generation = config_generation + 1
                   WHERE id = %s AND active AND config_expires_at IS NOT NULL""",
                (project_id,),
            )
            return config

        cursor.execute(
            """INSERT INTO hookstride_data.projects (
                   id, active, monthly_limit, config_expires_at,
                   log_retention_days, config_generation, environment
               ) VALUES (%s, true, %s, statement_timestamp() + interval '5 minutes', %s, 1, %s)
               ON CONFLICT (id) DO UPDATE
               SET active = EXCLUDED.active, monthly_limit = EXCLUDED.monthly_limit,
                   config_expires_at = EXCLUDED.config_expires_at,
                   config_generation = projects.config_generation + 1,
                   log_retention_days = EXCLUDED.log_retention_days
               WHERE projects.config_expires_at IS NOT NULL
                 AND projects.environment = EXCLUDED.environment""",
            (
                project_id, config.limit, settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
                config.environment,
            ),
        )
        if cursor.rowcount != 1:
            raise ProjectSyncConflict("This project ID belongs to a Go-managed fixture.")

        sync_api_keys(cursor, project_id, config.keys, key_scopes=config.key_scopes)
        sync_destinations(cursor, project_id, config.destinations)
        sync_destination_delivery(
            cursor, project_id, config.delivery, config.delivery_replay_policies,
        )
        sync_history_key(cursor, project_id, history_key)
        if not sync_inbound_sources(
            cursor, project_id, config.inbound, revisions=config.inbound_revisions,
        ):
            raise ProjectSyncConflict("An inbound source belongs to a different Go project.")
        return config


def sync_api_keys(cursor, project_id, keys, *, key_scopes=None):
    digests = {digest for digest, _ in keys}
    grants = dict.fromkeys(digests) if key_scopes is None else key_scopes
    if set(grants) != digests or any(
        scopes is not None
        and (not issuable_project_scopes(scopes) or scopes != sorted(scopes))
        for scopes in grants.values()
    ):
        raise ProjectSyncConflict("Invalid or incomplete API key scope projection.")
    # The explicit family uses a domain-separated lookup digest. Older
    # publishers storing only SHA256(raw_key) cannot accidentally grant it
    # unrestricted access to the newer runtime.
    projected = [
        (scoped_go_digest(digest) if grants[digest] is not None else digest,
         expiry, sorted(grants[digest]) if grants[digest] is not None else None)
        for digest, expiry in keys
    ]
    if len({digest for digest, _, _ in projected}) != len(projected):
        raise ProjectSyncConflict("Conflicting API key digest projection.")
    if projected:
        cursor.executemany(
            """INSERT INTO hookstride_data.api_keys (digest, project_id, expires_at, scopes)
               VALUES (%s, %s, CASE WHEN %s::text[] IS NULL THEN %s::timestamptz
                  ELSE LEAST(%s::timestamptz, statement_timestamp() + interval '2 minutes')
               END, %s::text[])
               ON CONFLICT (digest) DO UPDATE
               SET expires_at = EXCLUDED.expires_at, revoked_at = NULL
               WHERE api_keys.project_id = EXCLUDED.project_id
                 AND api_keys.scopes IS NOT DISTINCT FROM EXCLUDED.scopes""",
            [(digest, project_id, scopes, expiry, expiry, scopes)
             for digest, expiry, scopes in projected],
        )
        if cursor.rowcount != len(projected):
            raise ProjectSyncConflict(
                "An API key digest belongs to a different Go project or has different scopes."
            )

    cursor.execute(
        """UPDATE hookstride_data.api_keys SET revoked_at = statement_timestamp()
           WHERE project_id = %s AND revoked_at IS NULL
             AND NOT (digest = ANY(%s::bytea[]))""",
        (project_id, [digest for digest, _, _ in projected]),
    )


def mark_scoped_event_key_projection(cursor, project_id):
    """Record the current commissioned publisher generation in the same commit."""
    if not scoped_issuance_configured():
        return
    cursor.execute(
        """UPDATE hookstride_data.projects
           SET scoped_event_key_generation = config_generation
           WHERE id = %s AND active AND environment='production'
             AND config_expires_at > statement_timestamp()
             AND delivery_authority_handoff_epoch IS NOT NULL""",
        (project_id,),
    )
    if cursor.rowcount != 1:
        raise ProjectSyncConflict("Scoped key publisher authority changed.")
    # The Django service may update before the Go schema. Keep v1 working,
    # and attest v2 only once its validated schema is present.
    cursor.execute("""SELECT EXISTS (
        SELECT FROM pg_constraint WHERE conrelid='hookstride_data.api_keys'::regclass
        AND conname='go_api_key_project_scopes_v2' AND convalidated
    ) AND EXISTS (
        SELECT FROM pg_attribute WHERE attrelid='hookstride_data.projects'::regclass
        AND attname='scoped_project_key_generation' AND NOT attisdropped
    )""")
    if cursor.fetchone()[0]:
        cursor.execute(
            """UPDATE hookstride_data.projects
               SET scoped_project_key_generation = config_generation
               WHERE id = %s AND scoped_event_key_generation = config_generation
                 AND active AND environment='production'
                 AND config_expires_at > statement_timestamp()
                 AND delivery_authority_handoff_epoch IS NOT NULL""",
            (project_id,),
        )
        if cursor.rowcount != 1:
            raise ProjectSyncConflict("Scoped project key publisher authority changed.")
    cursor.execute("""SELECT EXISTS (
        SELECT FROM pg_constraint WHERE conrelid='hookstride_data.api_keys'::regclass
        AND conname='go_api_key_project_scopes_v3' AND convalidated
    ) AND EXISTS (
        SELECT FROM pg_attribute WHERE attrelid='hookstride_data.projects'::regclass
        AND attname='scoped_resource_key_generation' AND NOT attisdropped
    )""")
    if cursor.fetchone()[0]:
        cursor.execute(
            """UPDATE hookstride_data.projects
               SET scoped_resource_key_generation = config_generation
               WHERE id = %s AND scoped_project_key_generation = config_generation
                 AND active AND environment='production'
                 AND config_expires_at > statement_timestamp()
                 AND delivery_authority_handoff_epoch IS NOT NULL""",
            (project_id,),
        )
        if cursor.rowcount != 1:
            raise ProjectSyncConflict("Scoped resource key publisher authority changed.")


def sync_destinations(cursor, project_id, destinations):
    ids = [destination_id for destination_id, _ in destinations]
    names = [name for _, name in destinations]
    cursor.execute(
        """INSERT INTO hookstride_data.destinations (project_id, id, name, active)
           SELECT %s, id, name, true FROM unnest(%s::uuid[], %s::text[]) AS d(id, name)
           ON CONFLICT (project_id, id) DO UPDATE SET active = true, name = EXCLUDED.name
           WHERE destinations.transport = 'http'
             AND (NOT destinations.active OR destinations.name IS DISTINCT FROM EXCLUDED.name)""",
        (project_id, ids, names),
    )
    cursor.execute(
        """UPDATE hookstride_data.destinations SET active = false
           WHERE project_id = %s AND transport = 'http' AND active
             AND NOT (id = ANY(%s::uuid[]))""",
        (project_id, ids),
    )
