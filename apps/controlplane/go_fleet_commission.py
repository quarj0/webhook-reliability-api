"""Activate a prepared workspace only after the existing database fences prove readiness."""

import json
import os
from datetime import UTC
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from psycopg.types.json import Jsonb

from apps.billing.go_escrow import (
    GoEscrowConflict,
    _lock_target_workspace,
    _read_allocation,
    _target_grant,
    _target_identity,
    allocation_plan_current,
    extend_flex_allowance,
    renew_workspace_allowance,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.plan_policy import FEATURE_PLANS, polling_consumer_group_limit
from apps.controlplane.go_dashboard_replay_key import publish_dashboard_replay_key
from apps.controlplane.go_delivery_sync import sync_destination_delivery
from apps.controlplane.go_history_key import (
    fleet_history_token,
    history_key_digest,
    sync_history_key,
)
from apps.controlplane.go_inbound_sync import sync_inbound_sources
from apps.controlplane.go_mtls_sync import (
    commission_mtls_scope,
    publish_mtls_snapshot,
    staging_mtls_enabled,
)
from apps.controlplane.go_paid_pending_publisher import (
    _require_dormant_guard,
    prepare_paid_workspace,
)
from apps.controlplane.go_project_sync import (
    mark_scoped_event_key_projection,
    read_locked_configuration,
    sync_api_keys,
    sync_destinations,
)
from apps.events.django_admission import (
    _locked_workspace_scope,
    _workspace_drain_counts,
    freeze_workspace_admission,
    read_workspace_drain,
)
from apps.events.legacy_receipts import stage_legacy_outbound_receipts
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventRoute,
    IncomingMessage,
    IncomingReceipt,
    IncomingSource,
    LocalForwardingSession,
)
from apps.webhooks.models import Project


def _require_guards(cursor, worker_login):
    _require_dormant_guard(cursor)
    cursor.execute(
        """SELECT current_user = session_user
           AND current_setting('session_replication_role') = 'origin'
           AND current_user = (
               SELECT pg_get_userbyid(relowner) FROM pg_class
               WHERE oid = 'hookstride_data.projects'::regclass
           )
           AND to_regprocedure('hookstride_data.prune_commissioned_history(uuid)') IS NOT NULL
           AND has_function_privilege(
               %s, 'hookstride_data.prune_commissioned_history(uuid)', 'EXECUTE'
           )
           AND EXISTS (
               SELECT FROM hookstride_data.compatible_delivery_logins
               WHERE login_oid = to_regrole(%s)::oid
           )
           AND NOT EXISTS (
               SELECT FROM (VALUES
                 ('recovery_notice_sequences', 'recovery_notice_sequences_delivery_login'),
                 ('recovery_notices', 'recovery_notices_delivery_login'),
                 ('destination_circuits', 'circuits_delivery_login'),
                 ('destination_dispatch_limits', 'dispatch_limits_delivery_login'),
                 ('destination_permits', 'permits_delivery_login'),
                 ('destination_delivery', 'destination_publisher_login'),
                 ('delivery_outbox', 'outbox_delivery_claim_login'),
                 ('events', 'event_delivery_login'),
                 ('delivery_attempts', 'attempt_delivery_login'),
                 ('projects', 'projects_delivery_authority_guard'),
                 ('monthly_usage', 'workspace_intake_usage_guard'),
                 ('acceptance_receipts', 'legacy_acceptance_receipt_guard')
               ) AS guard(rel, name)
               WHERE NOT EXISTS (
                   SELECT FROM pg_trigger
                   WHERE tgrelid = to_regclass('hookstride_data.' || guard.rel)
                     AND tgname = guard.name AND tgenabled IN ('O', 'A')
                     AND tgfoid = CASE guard.rel
                         WHEN 'projects' THEN to_regprocedure(
                             'hookstride_data.check_delivery_authority_change()')
                         WHEN 'monthly_usage' THEN to_regprocedure(
                             'hookstride_data.reserve_workspace_intake()')
                         WHEN 'acceptance_receipts' THEN to_regprocedure(
                             'hookstride_data.guard_legacy_acceptance_receipt()')
                         ELSE to_regprocedure('hookstride_data.check_delivery_claim_login()')
                     END
               )
           )""",
        (worker_login, worker_login),
    )
    if not cursor.fetchone()[0]:
        raise GoEscrowConflict("Go ownership guards or compatible worker credentials are missing.")


def _configuration(project_id, delivery_key, inbound_key, *, initial, mtls_authority_deadline=None):
    config = read_locked_configuration(
        project_id, delivery_key, inbound_key, fleet=True,
        mtls_authority_deadline=mtls_authority_deadline,
    )
    if config.disabled_reason:
        raise GoEscrowConflict(config.disabled_reason)
    required = {record.destination for record in config.mtls.required}
    expected = {destination for destination, _ in config.destinations} - required
    if expected != {destination for destination, _ in config.delivery}:
        raise GoEscrowConflict("Every active destination needs a Go delivery configuration.")
    if (
        not (settings.WEBHOOK_INGRESS_ENABLED and settings.GO_PAYLOAD_CONTRACTS_ENABLED)
        and EndpointDeliveryContract.objects.filter(
            endpoint__project_id=project_id, endpoint__is_active=True,
        ).exists()
    ):
        raise GoEscrowConflict("Enable Go payload contracts before transferring this project.")
    sources = set(IncomingSource.objects.filter(
        project_id=project_id, is_active=True,
    ).values_list("pk", flat=True))
    if sources != {source for source, _ in config.inbound}:
        raise GoEscrowConflict("An active inbound source is not supported by Go configuration.")
    if sources:
        cipher = AESGCM(inbound_key)
        for source, encrypted in config.inbound:
            aad = f"hookstride:go-inbound:v1:{project_id}:{source}".encode("ascii")
            body = json.loads(cipher.decrypt(encrypted[:12], encrypted[12:], aad))
            expected = EventRoute.objects.filter(
                source_id=source, is_active=True, endpoint__is_active=True,
            ).count()
            if len(body["routes"]) != expected:
                raise GoEscrowConflict("An active inbound route is missing from Go configuration.")
    if initial and (
        IncomingMessage.objects.filter(source__project_id=project_id).exists()
        or IncomingReceipt.objects.filter(source__project_id=project_id).exists()
        or LocalForwardingSession.objects.filter(
            source__project_id=project_id, revoked_at__isnull=True,
        ).exists()
    ):
        raise GoEscrowConflict("Legacy inbound history or forwarding requires its own transfer.")
    return config


def _active_scope(workspace_id):
    return list(Project.objects.filter(
        account_id=workspace_id, account__is_active=True, is_active=True,
    ).order_by("pk").values_list("pk", flat=True)[:201])


def commission_workspace(
    target, *, workspace_id, expected_target_id, worker_login, legacy_login, publisher_login,
    delivery_key, inbound_key, polling_publisher=None,
):
    """Retry the existing prepare, freeze, drain, receipt and activation steps.

    This is an explicit operator path. The target must already have the
    reviewed authority SQL and distinct, attested restricted roles installed.
    The public intake remains unavailable until the final target commit.
    """
    workspace_id, expected = UUID(str(workspace_id)), UUID(str(expected_target_id))
    if _target_identity(target) != expected:
        raise GoEscrowConflict("Go target identity does not match.")
    if len({worker_login, legacy_login, publisher_login}) != 3 or not all(
        (worker_login, legacy_login, publisher_login)
    ) or len(delivery_key) != 32 or len(inbound_key) != 32:
        raise GoEscrowConflict("Distinct roles and both configuration keys are required.")
    scope = _active_scope(workspace_id)
    if not 0 < len(scope) <= 200:
        raise GoEscrowConflict("Expected between 1 and 200 active projects.")
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        cursor.execute(
            """SELECT id, active, delivery_authority_handoff_epoch
               FROM hookstride_data.projects WHERE id = ANY(%s) ORDER BY id FOR UPDATE""",
            (scope,),
        )
        rows = cursor.fetchall()
    owned = [row for row in rows if row[1]]
    if owned:
        if len(owned) != len(scope) or len({row[2] for row in owned}) != 1 or not owned[0][2]:
            raise GoEscrowConflict("Existing Go ownership requires explicit reconciliation.")
        epoch = owned[0][2]
        now = timezone.now().astimezone(UTC)
        allocation = WorkspaceGoAllocation.objects.filter(
            workspace_id=workspace_id, month=now.date().replace(day=1),
            target_id=expected, consumed__isnull=True, expires_at__gt=now,
        ).first()
        if allocation is None:
            allocation = renew_workspace_allowance(
                target, workspace_id=workspace_id, expected_target_id=expected,
            )
        if allocation.source == WorkspaceGoAllocation.Source.FLEX:
            allocation = extend_flex_allowance(
                target, workspace_id=workspace_id, allocation_id=allocation.pk,
            )
        _publish(target, allocation, scope, epoch, worker_login, publisher_login,
                 delivery_key, inbound_key, initial=False, polling_publisher=polling_publisher)
        return "refreshed"

    # Validate configurations before reserving balances or freezing a workspace.
    with transaction.atomic(durable=True):
        for project_id in scope:
            _configuration(project_id, delivery_key, inbound_key, initial=True)
    allocation = prepare_paid_workspace(
        target, workspace_id=workspace_id, expected_target_id=expected,
    )
    if set(allocation.project_ids) != {str(pk) for pk in scope}:
        raise GoEscrowConflict("Workspace scope changed during preparation.")
    epoch = allocation.pk
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        for project_id in scope:
            cursor.execute(
                """SELECT delivery_authority_epoch, delivery_authority_handoff_epoch,
                          delivery_authority_login = to_regrole(%s)::oid,
                          delivery_publisher_login = to_regrole(%s)::oid,
                          delivery_authority_allocation_id, delivery_authority_grant_epoch
                   FROM hookstride_data.projects WHERE id=%s AND NOT active FOR UPDATE""",
                (worker_login, publisher_login, project_id),
            )
            row = cursor.fetchone()
            if row == (1, epoch, True, True, allocation.pk, allocation.epoch):
                continue
            if row is None or row[0] != 0:
                raise GoEscrowConflict("A different worker authority already owns this project.")
            cursor.execute(
                """UPDATE hookstride_data.projects
                   SET delivery_publisher_login = to_regrole(%s)::oid
                   WHERE id=%s""",
                (publisher_login, project_id),
            )
            cursor.execute(
                """SELECT hookstride_data.prepare_paid_delivery_claim_login(
                     %s, %s::name, %s::name, %s, %s, %s, %s)""",
                (project_id, worker_login, legacy_login, workspace_id,
                 allocation.pk, allocation.epoch, epoch),
            )
    freeze_workspace_admission(workspace_id=workspace_id, project_ids=scope, epoch=epoch)
    if not read_workspace_drain(workspace_id=workspace_id, project_ids=scope, epoch=epoch).drained:
        return "draining"
    stage_legacy_outbound_receipts(
        target, workspace_id=workspace_id, project_ids=scope, epoch=epoch,
        expected_target_id=expected,
    )
    _publish(target, allocation, scope, epoch, worker_login, publisher_login,
             delivery_key, inbound_key, initial=True, polling_publisher=polling_publisher)
    return "activated"



def _polling_snapshot_unchanged(cursor, allocation, project_id, epoch, destinations):
    """Preserve existing admission only for a byte-equivalent, current snapshot.

    A separate publisher cannot share the privileged owner transaction. Avoid
    interrupting already commissioned pull traffic on ordinary HTTP/key/config
    refreshes when the previous exact polling projection is still current.
    New, paused, renamed, downgraded, stale or unverified snapshots fence first.
    """
    if not destinations:
        return False
    cursor.execute(
        """SELECT true FROM hookstride_data.projects p
           JOIN hookstride_data.polling_project_projection_receipts r ON r.project_id=p.id
           WHERE p.id=%s AND p.active AND p.environment='production'
             AND p.polling_admission_epoch=%s AND p.polling_lease_epoch IS NOT NULL
             AND r.handoff_epoch=%s
             AND r.workspace_id=%s AND r.target_id=%s
             AND r.allocation_id=%s AND r.grant_epoch=%s
             AND r.config_generation=p.config_generation AND r.group_limit=%s
             AND EXISTS (SELECT FROM hookstride_data.polling_runtime_receipts
                         WHERE target_id=r.target_id
                           AND login_oid=to_regrole('hookstride_go_polling_runtime')::oid
                           AND expires_at>clock_timestamp() AND protocol='lease_v1')
             AND (SELECT COALESCE(jsonb_agg(jsonb_build_object('id',d.id::text,'name',d.name)
                  ORDER BY d.id),'[]'::jsonb) FROM hookstride_data.destinations d
                  WHERE d.project_id=p.id AND d.transport='polling' AND d.active)=%s
           FOR SHARE OF p""",
        (
            project_id, epoch, epoch, allocation.workspace_id, allocation.target_id,
            allocation.pk, allocation.epoch, polling_consumer_group_limit(allocation.source),
            Jsonb([{"id": str(key), "name": name} for key, name in destinations]),
        ),
    )
    return cursor.fetchone() is not None


def _publish(target, allocation, scope, epoch, worker_login, publisher_login,
             delivery_key, inbound_key, *, initial, polling_publisher=None):
    polling_projections = []
    workspace_id = allocation.workspace_id
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        with transaction.atomic(durable=True):
            projects = _locked_workspace_scope(workspace_id, scope, epoch)
            if any(project.django_admission_epoch != epoch for project in projects):
                raise GoEscrowConflict("Django admission is not fenced for this handoff.")
            if initial and not _workspace_drain_counts(workspace_id).drained:
                raise GoEscrowConflict("Django delivery is not drained.")
            allocation = _read_allocation(workspace_id, allocation.pk)
            now = timezone.now()
            if (
                allocation.consumed is not None or allocation.refund_seal_requested_at is not None
                or allocation.expires_at <= now or not allocation_plan_current(allocation, now)
                or set(allocation.project_ids) != {str(pk) for pk in scope}
            ):
                raise GoEscrowConflict("The workspace reservation is no longer current.")
            sealed, _, expired = _target_grant(cursor, allocation, seal=False)
            if sealed is not None or expired:
                raise GoEscrowConflict("The target grant is sealed or expired.")
            retention = {
                "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
                "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
                "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
            }[allocation.source]
            for project_id in scope:
                config = _configuration(
                    project_id, delivery_key, inbound_key, initial=initial,
                    mtls_authority_deadline=allocation.expires_at,
                )
                preserve_polling = polling_publisher is not None and _polling_snapshot_unchanged(
                    cursor, allocation, project_id, epoch, config.polling_destinations,
                )
                cursor.execute(
                    """UPDATE hookstride_data.projects p
                       SET active = true, monthly_limit = NULL,
                           config_generation = config_generation + 1,
                           polling_admission_epoch = CASE WHEN %s THEN polling_admission_epoch
                                                          ELSE NULL END,
                           polling_lease_epoch = CASE WHEN %s THEN polling_lease_epoch
                                                      ELSE NULL END,
                           config_expires_at = statement_timestamp() + interval '5 minutes',
                           log_retention_days = %s, paid_pending_allocation_id = NULL,
                           paid_pending_allocation_epoch = NULL,
                           delivery_authority_allocation_id = %s,
                           delivery_authority_grant_epoch = %s
                       WHERE p.id = %s AND p.active = %s
                         AND p.delivery_authority_handoff_epoch = %s
                         AND p.delivery_authority_epoch = 1
                         AND p.delivery_authority_login = to_regrole(%s)::oid
                         AND p.delivery_publisher_login = to_regrole(%s)::oid
                         AND EXISTS (
                             SELECT FROM hookstride_data.workspace_intake_projects b
                             JOIN hookstride_data.workspace_intake_grant_projects gp
                               ON gp.project_id = b.project_id
                             WHERE b.project_id=p.id AND b.workspace_id=%s
                               AND gp.allocation_id=%s
                         ) RETURNING config_generation""",
                    (
                        preserve_polling, preserve_polling, retention, allocation.pk,
                        allocation.epoch,
                        project_id, not initial, epoch, worker_login, publisher_login,
                        workspace_id, allocation.pk,
                    ),
                )
                generation = cursor.fetchone()
                if generation is None:
                    raise GoEscrowConflict("Project worker or grant authority changed.")
                if polling_publisher is not None:
                    polling_projections.append((
                        allocation.target_id, project_id, workspace_id, epoch,
                        allocation.pk, allocation.epoch, generation[0],
                        polling_consumer_group_limit(allocation.source),
                        Jsonb([{"id": str(key), "name": name}
                               for key, name in config.polling_destinations]),
                    ))
                cursor.execute(
                    """UPDATE hookstride_data.managed_inbound_authority
                       SET prepared_allocation_id=NULL, expires_at=%s
                       WHERE project_id=%s AND
                         ((%s AND prepared_allocation_id=%s)
                           OR (NOT %s AND prepared_allocation_id IS NULL))""",
                    (allocation.expires_at, project_id, initial, allocation.pk, initial),
                )
                if cursor.rowcount != 1:
                    raise GoEscrowConflict("Inbound authority changed.")
                if settings.GO_DASHBOARD_READ_TOKEN:
                    token = fleet_history_token(settings.GO_DASHBOARD_READ_TOKEN, project_id)
                    sync_history_key(cursor, project_id, history_key_digest(token, project_id))
                else:
                    sync_history_key(cursor, project_id, None)
                publish_dashboard_replay_key(
                    cursor, project_id, workspace_id, epoch,
                    bulk_allowed=allocation.source in FEATURE_PLANS["bulk_replay"],
                )
                sync_api_keys(cursor, project_id, config.keys, key_scopes=config.key_scopes)
                sync_destinations(cursor, project_id, config.destinations)
                # Ordinary publication may expire a required config but
                # it must never overwrite it or refresh its TLS credentials.
                mtls_enabled = (
                    staging_mtls_enabled() and target.info.dbname == "hookstride_go_staging"
                )
                mtls_publisher = os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN")
                mtls = commission_mtls_scope(
                    cursor, config.mtls, publisher_login=mtls_publisher, worker_login=worker_login,
                    allocation_expires_at=allocation.expires_at,
                    listener_login=os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS_LISTENER_LOGIN"),
                    writer_login=os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS_INGRESS_WRITER_LOGIN"),
                ) if mtls_enabled else None
                required = tuple(record.destination for record in mtls.required) if mtls else ()
                sync_destination_delivery(
                    cursor, project_id, config.delivery, config.delivery_replay_policies,
                    preserve_required=required,
                )
                if mtls:
                    publish_mtls_snapshot(cursor, mtls, publisher_login=mtls_publisher)
                if not sync_inbound_sources(
                    cursor, project_id, config.inbound, revisions=config.inbound_revisions,
                ):
                    raise GoEscrowConflict("An inbound source belongs to another project.")
                mark_scoped_event_key_projection(cursor, project_id)

    # The privileged fleet commit is complete before the restricted publisher
    # connects. Its exact generation gate rejects superseded snapshots. The
    # owner has fenced every changed or unverified polling snapshot. Exact
    # unchanged snapshots keep their existing authority during refresh; a
    # failure never opens new polling admission or falls back to HTTP.
    if polling_publisher is not None:
        with polling_publisher.transaction(), polling_publisher.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '3s'")
            cursor.execute("SET LOCAL lock_timeout = '2s'")
            for projection in polling_projections:
                cursor.execute(
                    """SELECT hookstride_data.publish_polling_projection(
                        %s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    projection,
                )
                cursor.fetchone()
