"""Same-DB configuration staging for paid versioned workspace projects.

This publishes no credits or worker credential. The already commissioned
restricted roster publisher must subsequently prove exact current membership
before normal versioned intake admits anything.
"""

from hashlib import sha256
from uuid import uuid4

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from psycopg.types.json import Jsonb

from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import (
    CustomWorkspacePeriod,
    EventPlanFreePeriod,
    EventPlanPurchase,
)
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.go_delivery_sync import sync_destination_delivery
from apps.controlplane.go_history_key import (
    fleet_history_token,
    history_key_digest,
    sync_history_key,
)
from apps.controlplane.go_inbound_sync import sync_inbound_sources
from apps.controlplane.go_project_sync import (
    mark_scoped_event_key_projection,
    sync_api_keys,
    sync_destinations,
)
from apps.destinations.models import InboundMTLSCredential
from apps.ingress.models import IncomingSource
from apps.ingress.versioned_bearer_profile import attest_bearer_source_profile
from apps.webhooks.models import Project


def has_versioned_workspace_history(target, workspace_id):
    """Pending payment alone cannot stop existing legacy Free."""
    if (
        CustomWorkspacePeriod.objects.filter(
            workspace_id=workspace_id,
            starts_at__isnull=False,
        ).exists()
        or EventPlanPurchase.objects.filter(
            workspace_id=workspace_id,
            activated_at__isnull=False,
        ).exists()
        or EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()
    ):
        return True
    with target.cursor() as cursor:
        # A target-only orphan (including a sealed historical grant) must
        # never let the old monthly fleet allocator reopen this workspace.
        cursor.execute(
            "SELECT to_regclass('hookstride_data.event_plan_meter_lots'),"
            "to_regclass('hookstride_data.custom_period_grants')"
        )
        event_table, custom_table = cursor.fetchone()
        if event_table is not None:
            cursor.execute(
                "SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots "
                "WHERE workspace_id=%s)",
                (workspace_id,),
            )
            if cursor.fetchone() == (True,):
                return True
        if custom_table is not None:
            cursor.execute(
                "SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants "
                "WHERE workspace_id=%s)",
                (workspace_id,),
            )
            if cursor.fetchone() == (True,):
                return True
    return False


def _database_identity(cursor):
    cursor.execute(
        """SELECT current_database()::text,d.oid::bigint,
                  (pg_control_system()).system_identifier::text,
                  inet_server_addr()::text,inet_server_port(),a.id::text
           FROM pg_database d CROSS JOIN hookstride_data.workspace_escrow_authority a
           WHERE d.datname=current_database() AND a.singleton""",
    )
    row = cursor.fetchone()
    if row is None:
        raise GoEscrowConflict("Exact same-database versioned target unavailable.")
    return row


def _current_commercial_plan(cursor, workspace_id, target_id):
    cursor.execute(
        "SELECT hookstride_data.versioned_delivery_project_capacity(%s,%s)",
        (workspace_id, target_id),
    )
    capacity = cursor.fetchone()[0]
    if capacity is None:
        # Depleted open Flex keeps its actual paid feature identity; only
        # new project creation is unavailable at zero remaining credits.
        from apps.billing.workspace_entitlements import verified_versioned_resource_plan

        current=verified_versioned_resource_plan(workspace_id)
        return ("flex",None) if current==("flex",1) else (None,None)
    plan = {1: "free", 3: "flex", 10: "team"}.get(capacity)
    # Custom includes 10 projects, the same number as Team. Never infer
    # plan identity from that capacity. The source grant is owner-private.
    cursor.execute("SELECT to_regclass('hookstride_data.custom_period_grants')")
    if cursor.fetchone()[0] is not None:
        cursor.execute(
            "SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants "
            "WHERE workspace_id=%s AND target_id=%s AND sealed_at IS NULL)",
            (workspace_id, target_id),
        )
        if cursor.fetchone() == (True,):
            plan = "custom"
    if plan is None:
        raise GoEscrowConflict("Exact versioned workspace plan unavailable.")
    return plan,capacity


@transaction.atomic(durable=True)
def prepare_versioned_workspace_configuration(
    target,
    *,
    workspace_id,
    expected_target_id,
    worker_login,
    legacy_login,
    publisher_login,
    delivery_key,
    inbound_key,
):
    """One same-DB source/Go transaction; no grant, debit, or legacy fallback."""
    return _prepare_versioned_workspace_configuration_locked(
        target,workspace_id=workspace_id,expected_target_id=expected_target_id,
        worker_login=worker_login,legacy_login=legacy_login,publisher_login=publisher_login,
        delivery_key=delivery_key,inbound_key=inbound_key,
    )


def _prepare_versioned_workspace_configuration_locked(
    target, *, workspace_id, expected_target_id, worker_login, legacy_login,
    publisher_login, delivery_key, inbound_key, pristine_free=False,
    legacy_calendar_free=False,
):
    if not connection.in_atomic_block:
        raise GoEscrowConflict("Versioned configuration requires a source transaction.")
    from apps.controlplane.go_fleet_commission import (
        _configuration,
        _require_guards,
        _require_pristine_additions,
    )

    if connection.vendor != "postgresql":
        raise GoEscrowConflict("Versioned configuration requires PostgreSQL.")
    with target.cursor() as external:
        target_identity = _database_identity(external)
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='2s'")
        cursor.execute("SET LOCAL statement_timeout='5s'")
        if (
            _database_identity(cursor) != target_identity
            or target_identity[-1] != str(expected_target_id)
        ):
            raise GoEscrowConflict(
                "Versioned configuration requires the exact same database."
            )
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{workspace_id}",),
        )
        if cursor.fetchone() != (True,):
            raise GoEscrowConflict("Versioned workspace configuration busy.")
        lock_workspace(workspace_id, require_active=True)
        _require_guards(cursor, worker_login)
        plan,creation_capacity = _current_commercial_plan(cursor, workspace_id, expected_target_id)
        if pristine_free or legacy_calendar_free:
            cursor.execute(
                "SELECT hookstride_data.versioned_legacy_free_calendar_workspace(%s,%s)"
                if legacy_calendar_free else
                "SELECT hookstride_data.versioned_pristine_free_workspace(%s,%s)",
                (workspace_id,expected_target_id),
            )
            if plan is not None or cursor.fetchone()!=(True,):
                raise GoEscrowConflict("Exact new Free source unavailable.")
            plan,creation_capacity="free",1
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.stage_versioned_mtls_delivery("
            "uuid,uuid,uuid,uuid,text,bigint,uuid,bytea,timestamptz,bytea)') IS NOT NULL"
        )
        mtls_installed = cursor.fetchone() == (True,)
        mtls_manifest = mtls_deadline = None
        if mtls_installed:
            cursor.execute(
                """SELECT runtime_manifest_digest
                   FROM hookstride_data.versioned_billing_connection_pin
                   WHERE singleton AND target_id=%s AND commissioning_until>clock_timestamp()""",
                (expected_target_id,),
            )
            pin = cursor.fetchone()
            if pin:
                mtls_manifest = pin[0]
                if plan in {"flex", "team", "custom"}:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_mtls_workspace_until(%s,%s,%s)",
                        (workspace_id, expected_target_id, mtls_manifest),
                    )
                    mtls_deadline = cursor.fetchone()[0]
        projects = list(
            Project.objects.select_for_update(nowait=True)
            .filter(
                account_id=workspace_id,
                is_active=True,
                environment=Project.Environment.PRODUCTION,
            )
            .order_by("pk")[:201]
        )
        if not projects or len(projects) > 200:
            raise GoEscrowConflict("Versioned project scope unavailable.")
        changed = False
        pending = False
        for project in projects:
            cursor.execute(
                """SELECT active,versioned_billing_target_id,delivery_authority_handoff_epoch
                   FROM hookstride_data.projects WHERE id=%s FOR UPDATE NOWAIT""",
                (project.pk,),
            )
            row = cursor.fetchone()
            if row is None:
                if creation_capacity is None:
                    # An uncommissioned source project must never prevent
                    # refreshed delivery/read authority for already-funded work.
                    pending = True
                    continue
                raise GoEscrowConflict(
                    "Fleet discovery must prepare the inert project shell."
                )
            initial = not row[0]
            if initial:
                if creation_capacity is None:
                    pending = True
                    continue
                if project.django_admission_epoch is not None:
                    raise GoEscrowConflict(
                        "Pristine source project or current paid scope unavailable."
                    )
                _require_pristine_additions({project.pk})
                project.django_admission_epoch = uuid4()
                project.save(update_fields=["django_admission_epoch"])
            elif (
                project.django_admission_epoch is None
                or row[2] != project.django_admission_epoch
            ):
                raise GoEscrowConflict("Existing versioned source handoff differs.")
            cursor.execute(
                "SELECT to_regprocedure('hookstride_data.record_versioned_bearer_projections"
                "(uuid,uuid,uuid,bigint,jsonb)') IS NOT NULL"
            )
            if cursor.fetchone() == (True,):
                # The profile attestation and owner-sealed target config
                # must come from the same source publication transaction.
                bearer_sources = IncomingSource.objects.filter(
                    project_id=project.pk, is_active=True,
                    provider__in=("telegram", "chargebee"),
                ).order_by("pk").values_list("pk", flat=True)
                for source_id in bearer_sources.iterator(chunk_size=100):
                    if not attest_bearer_source_profile(source_id):
                        raise GoEscrowConflict(
                            "Versioned bearer source credential profile unavailable."
                        )
            cursor.execute("SELECT hookstride_data.versioned_delivery_source_fingerprint(%s)",
                           (project.pk,))
            source_fingerprint=cursor.fetchone()[0]
            config = _configuration(
                project.pk,
                delivery_key,
                inbound_key,
                initial=initial,
                versioned_plan=plan or "unavailable",
                mtls_authority_deadline=mtls_deadline or timezone.now(),
            )
            if InboundMTLSCredential.objects.filter(
                project_id=project.pk,
                account_id=workspace_id,
                environment=Project.Environment.PRODUCTION,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
                certificate_expires_at__gt=timezone.now(),
            ).exists():
                # New client mTLS uses a separate exact current source
                # projection and no synthetic API key. File presence alone
                # never authorizes acceptance or bypasses the legacy fence.
                cursor.execute(
                    """SELECT to_regprocedure('hookstride_data.publish_versioned_mtls_inbound('
                       'uuid,text,uuid,bigint)') IS NOT NULL"""
                )
                if cursor.fetchone() != (True,):
                    raise GoEscrowConflict("Versioned inbound mTLS projection is not commissioned.")
            if config.mtls.required and not (mtls_installed and mtls_manifest):
                raise GoEscrowConflict("Versioned mTLS projection is not yet commissioned.")
            prepare = (
                "SELECT hookstride_data.prepare_pristine_versioned_free_project"
                "(%s,%s,%s,%s,%s::name,%s::name,%s::name)"
                if pristine_free else
                "SELECT hookstride_data.prepare_legacy_calendar_free_project"
                "(%s,%s,%s,%s,%s::name,%s::name,%s::name)"
                if legacy_calendar_free else
                "SELECT hookstride_data.prepare_versioned_delivery_project"
                "(%s,%s,%s,%s,%s::name,%s::name,%s::name)"
            )
            cursor.execute(
                prepare,
                (
                    workspace_id,
                    project.pk,
                    expected_target_id,
                    project.django_admission_epoch,
                    worker_login,
                    legacy_login,
                    publisher_login,
                ),
            )
            if cursor.fetchone() != (initial,):
                raise GoEscrowConflict("Versioned delivery preparation changed.")
            cursor.execute(
                """UPDATE hookstride_data.projects
                   SET config_generation=config_generation+1,
                       config_expires_at=clock_timestamp()+interval '5 minutes',
                       monthly_limit=NULL
                   WHERE id=%s AND active AND delivery_authority_handoff_epoch=%s
                     AND versioned_delivery_target_id=%s
                   RETURNING config_generation""",
                (project.pk, project.django_admission_epoch, expected_target_id),
            )
            receipt_generation=cursor.fetchone()
            if receipt_generation is None:
                raise GoEscrowConflict("Versioned configuration target changed.")
            cursor.execute(
                """UPDATE hookstride_data.managed_inbound_authority
                   SET activation_id=CASE WHEN expires_at<=clock_timestamp()
                                           THEN gen_random_uuid() ELSE activation_id END,
                       expires_at=clock_timestamp()+interval '5 minutes'
                   WHERE project_id=%s AND prepared_allocation_id IS NULL
                       AND (expires_at>clock_timestamp() OR %s)""",
                (project.pk, plan is not None),
            )
            if cursor.rowcount != 1 and plan is not None:
                raise GoEscrowConflict(
                    "Versioned inbound activation requires exact recovery."
                )
            if settings.GO_DASHBOARD_READ_TOKEN:
                token = fleet_history_token(
                    settings.GO_DASHBOARD_READ_TOKEN, project.pk
                )
                sync_history_key(
                    cursor, project.pk, history_key_digest(token, project.pk)
                )
            else:
                sync_history_key(cursor, project.pk, None)
            # No private legacy manual replay writer authority on a versioned
            # project. It will be republished only by the exact new-meter
            # replay adapter, independently scoped to this handoff.
            cursor.execute(
                "SELECT to_regclass('hookstride_data.dashboard_replay_keys')"
            )
            if cursor.fetchone()[0] is not None:
                cursor.execute(
                    "DELETE FROM hookstride_data.dashboard_replay_keys WHERE project_id=%s",
                    (project.pk,),
                )
            sync_api_keys(cursor, project.pk, config.keys, key_scopes=config.key_scopes)
            sync_destinations(cursor, project.pk, config.destinations)
            sync_destination_delivery(
                cursor,
                project.pk,
                config.delivery,
                config.delivery_replay_policies,
                preserve_required=tuple(record.destination for record in config.mtls.required),
            )
            if not sync_inbound_sources(
                cursor,
                project.pk,
                config.inbound,
                revisions=config.inbound_revisions,
                trusted_reference_ids=config.trusted_reference_ids,
                trusted_reference_inert_ids=config.trusted_reference_inert_ids,
            ):
                raise GoEscrowConflict("An inbound source belongs to another project.")
            mark_scoped_event_key_projection(cursor, project.pk)
            active_http = {destination for destination, _ in config.destinations}
            for material in config.mtls.required:
                cursor.execute(
                    """SELECT hookstride_data.stage_versioned_mtls_delivery(
                        %s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        project.pk,
                        material.destination,
                        workspace_id,
                        expected_target_id,
                        mtls_manifest,
                        receipt_generation[0],
                        material.generation,
                        material.ciphertext or b"",
                        material.expires_at,
                        material.replay_policy or None,
                    ),
                )
                cursor.fetchone()
                if material.destination in active_http:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_mtls_delivery_current(%s,%s)",
                        (project.pk, material.destination),
                    )
                    pending |= cursor.fetchone() != (True,)
            cursor.execute(
                """SELECT hookstride_data.finish_versioned_delivery_configuration(
                    %s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)""",
                (project.pk,workspace_id,expected_target_id,project.django_admission_epoch,
                 receipt_generation[0],source_fingerprint,
                 Jsonb({str(key):sha256(blob).hexdigest() for key,blob in config.delivery}),
                 Jsonb({str(key):sha256(blob).hexdigest() for key,blob in config.inbound})),
            )
            changed |= initial
            # Billing lineage is stamped only by the exact current roster
            # publisher. Polling's distinct publisher also still needs proof.
            pending |= row[1] != expected_target_id or bool(config.polling_destinations)
        if pending:
            return "draining"
        return "activated" if changed else "refreshed"


def pristine_free_selection(target, workspace_id, expected_target_id):
    """None means legacy/uninstalled; a pristine candidate never falls back."""
    with target.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.versioned_pristine_free_workspace(uuid,uuid)')",
        )
        if cursor.fetchone()[0] is None:
            return None
        cursor.execute(
            "SELECT hookstride_data.versioned_pristine_free_workspace(%s,%s)",
            (workspace_id,expected_target_id),
        )
        if cursor.fetchone()!=(True,):
            return None
        cursor.execute("SELECT to_regclass('hookstride_data.versioned_billing_connection_pin')")
        if cursor.fetchone()[0] is None:
            return (None,)
        cursor.execute(
            """SELECT runtime_manifest_digest FROM hookstride_data.versioned_billing_connection_pin
               WHERE singleton AND target_id=%s AND commissioning_until>clock_timestamp()""",
            (expected_target_id,),
        )
        return cursor.fetchone() or (None,)


@transaction.atomic(durable=True)
def bootstrap_pristine_versioned_free(
    target, *, workspace_id, expected_target_id, runtime_manifest_digest,
    worker_login, legacy_login, publisher_login, delivery_key, inbound_key,
):
    """Commit inert config and first 50k Free calendar together, or neither."""
    from apps.billing.event_plan_free import _activate_free_period_locked, free_period_runtime_ready

    if not runtime_manifest_digest or not free_period_runtime_ready(
        workspace_id,expected_target_id,runtime_manifest_digest,
    ):
        return "draining"
    _prepare_versioned_workspace_configuration_locked(
        target,workspace_id=workspace_id,expected_target_id=expected_target_id,
        worker_login=worker_login,legacy_login=legacy_login,publisher_login=publisher_login,
        delivery_key=delivery_key,inbound_key=inbound_key,pristine_free=True,
    )
    _activate_free_period_locked(
        workspace_id=workspace_id,target_id=expected_target_id,
        runtime_manifest_digest=runtime_manifest_digest,
    )
    return "activated"


def legacy_free_calendar_selection(target, workspace_id, expected_target_id):
    """Preserve active old terms; only prior expired/reconciled calendar eligibility."""
    with target.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.versioned_legacy_free_calendar_workspace(uuid,uuid)')",
        )
        if cursor.fetchone()[0] is None:
            return None
        cursor.execute(
            "SELECT hookstride_data.versioned_legacy_free_calendar_workspace(%s,%s)",
            (workspace_id,expected_target_id),
        )
        if cursor.fetchone()!=(True,):
            return None
        cursor.execute("SELECT to_regclass('hookstride_data.versioned_billing_connection_pin')")
        if cursor.fetchone()[0] is None:
            return (None,)
        cursor.execute(
            """SELECT runtime_manifest_digest FROM hookstride_data.versioned_billing_connection_pin
               WHERE singleton AND target_id=%s AND commissioning_until>clock_timestamp()""",
            (expected_target_id,),
        )
        return cursor.fetchone() or (None,)


def bootstrap_legacy_free_calendar(
    target, *, workspace_id, expected_target_id, runtime_manifest_digest,
    worker_login, legacy_login, publisher_login, delivery_key, inbound_key,
):
    """Settle expired old grants first; never stop a valid old Free calendar."""
    from apps.billing.event_plan_free import free_period_runtime_ready
    from apps.billing.go_escrow import seal_and_reconcile
    from apps.billing.models import WorkspaceGoAllocation

    if not runtime_manifest_digest or not free_period_runtime_ready(
        workspace_id,expected_target_id,runtime_manifest_digest,
    ):
        return "draining"
    with connection.cursor() as cursor:
        cursor.execute(
            "WITH now AS MATERIALIZED (SELECT clock_timestamp() instant) "
            "SELECT instant,date_trunc('month',instant AT TIME ZONE 'UTC')::date FROM now",
        )
        observed,month=cursor.fetchone()
    old=WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id,month__lt=month,consumed__isnull=True,
    ).order_by("epoch")
    for allocation in list(old[:100]):
        if allocation.expires_at>observed or allocation.target_id!=expected_target_id:
            raise GoEscrowConflict("A prior legacy reservation is not settled or expired.")
        seal_and_reconcile(target,workspace_id=workspace_id,allocation_id=allocation.pk)
    if old.exists():
        return "draining"
    return _bootstrap_legacy_free_calendar_locked(
        target,workspace_id=workspace_id,expected_target_id=expected_target_id,
        runtime_manifest_digest=runtime_manifest_digest,worker_login=worker_login,
        legacy_login=legacy_login,publisher_login=publisher_login,
        delivery_key=delivery_key,inbound_key=inbound_key,
    )


@transaction.atomic(durable=True)
def _bootstrap_legacy_free_calendar_locked(
    target, *, workspace_id, expected_target_id, runtime_manifest_digest,
    worker_login, legacy_login, publisher_login, delivery_key, inbound_key,
):
    from apps.billing.event_plan_free import _activate_free_period_locked

    _prepare_versioned_workspace_configuration_locked(
        target,workspace_id=workspace_id,expected_target_id=expected_target_id,
        worker_login=worker_login,legacy_login=legacy_login,publisher_login=publisher_login,
        delivery_key=delivery_key,inbound_key=inbound_key,legacy_calendar_free=True,
    )
    _activate_free_period_locked(
        workspace_id=workspace_id,target_id=expected_target_id,
        runtime_manifest_digest=runtime_manifest_digest,
    )
    return "activated"
