"""Activate a prepared workspace only after the existing database fences prove readiness."""

import json
from datetime import UTC
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.billing.go_escrow import (
    GoEscrowConflict,
    _grant_usage_delta,
    _lock_target_workspace,
    _prior_month_usage,
    _read_allocation,
    _target_grant,
    _target_identity,
    _target_usage,
    _usage_matches_grant,
    _validate_grant_identity,
    allocation_plan_current,
    extend_flex_allowance,
    is_fleet_allocation,
    prepare_managed_inbound_project,
    provision,
    reconcile_open_usage,
    renew_workspace_allowance,
    retained_scope_matches,
    settle_stale_fleet_grants,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.controlplane.go_delivery_sync import sync_destination_delivery
from apps.controlplane.go_history_key import (
    fleet_history_token,
    history_key_digest,
    sync_history_key,
)
from apps.controlplane.go_inbound_sync import sync_inbound_sources
from apps.controlplane.go_paid_pending_publisher import (
    _require_dormant_guard,
    prepare_paid_workspace,
    publish_inactive_paid_project_shells,
)
from apps.controlplane.go_project_sync import (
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
from apps.webhooks.models import AcceptanceReceipt, Account, Event, Project, UsageMonthly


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


def _configuration(project_id, delivery_key, inbound_key, *, initial):
    config = read_locked_configuration(project_id, delivery_key, inbound_key, fleet=True)
    if config.disabled_reason:
        raise GoEscrowConflict(config.disabled_reason)
    if len(config.delivery) != len(config.destinations):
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


def retire_archived_projects(target, *, workspace_id, expected_target_id, worker_login):
    """Disable only bound, archived projects; preserve usage, grant and history."""
    if _target_identity(target) != UUID(str(expected_target_id)):
        raise GoEscrowConflict("Go target identity does not match.")
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        with transaction.atomic(durable=True):
            if not Account.objects.select_for_update(no_key=True).filter(
                pk=workspace_id, is_active=True,
            ).exists():
                return 0
            archived = list(Project.objects.select_for_update(no_key=True).filter(
                account_id=workspace_id, is_active=False,
            ).values_list("pk", flat=True))
            if not archived:
                return 0
            cursor.execute(
                """UPDATE hookstride_data.projects p
                   SET active=false, config_generation=config_generation+1,
                       config_expires_at=LEAST(config_expires_at, statement_timestamp())
                   FROM hookstride_data.workspace_intake_projects b
                   WHERE p.id=b.project_id AND b.workspace_id=%s AND p.id=ANY(%s)
                     AND p.active AND p.delivery_authority_handoff_epoch IS NOT NULL
                     AND p.delivery_authority_login=to_regrole(%s)::oid""",
                (workspace_id, archived, worker_login),
            )
            return cursor.rowcount


def commission_workspace(
    target, *, workspace_id, expected_target_id, worker_login, legacy_login, publisher_login,
    delivery_key, inbound_key,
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
    retire_archived_projects(
        target, workspace_id=workspace_id, expected_target_id=expected, worker_login=worker_login,
    )
    settle_stale_fleet_grants(
        target, workspace_id=workspace_id, expected_target_id=expected,
    )
    scope = _active_scope(workspace_id)
    month = timezone.now().astimezone(UTC).date().replace(day=1)
    current = WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace_id, month=month, target_id=expected,
    ).order_by("-epoch").first()
    if not scope:
        if current is not None and current.consumed is None:
            reconcile_open_usage(target, workspace_id=workspace_id, allocation_id=current.pk)
        return "idle"
    if len(scope) > 200:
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
    if not owned:
        # The last commissioned project may have been archived. Recover its
        # existing handoff, not a fresh reservation or a new billing epoch.
        now = timezone.now().astimezone(UTC)
        allocation = WorkspaceGoAllocation.objects.filter(
            workspace_id=workspace_id, month=now.date().replace(day=1),
            target_id=expected, consumed__isnull=True, expires_at__gt=now,
        ).first()
        if allocation is not None:
            epoch = _archived_handoff(target, allocation, scope, worker_login, publisher_login)
            if epoch is not None:
                return _expand_paid_scope(
                    target, allocation, scope, set(scope), epoch, worker_login, legacy_login,
                    publisher_login, delivery_key, inbound_key,
                )
    if owned:
        if len({row[2] for row in owned}) != 1 or not owned[0][2]:
            raise GoEscrowConflict("Existing Go ownership requires explicit reconciliation.")
        epoch = owned[0][2]
        now = timezone.now().astimezone(UTC)
        allocation = WorkspaceGoAllocation.objects.filter(
            workspace_id=workspace_id, month=now.date().replace(day=1),
            target_id=expected, consumed__isnull=True, expires_at__gt=now,
        ).first()
        additions = set(scope) - {row[0] for row in owned}
        if additions:
            if allocation is None:
                raise GoEscrowConflict("New projects require a current paid fleet grant.")
            return _expand_paid_scope(
                target, allocation, scope, additions, epoch, worker_login, legacy_login,
                publisher_login, delivery_key, inbound_key,
            )
        if allocation is None:
            allocation = renew_workspace_allowance(
                target, workspace_id=workspace_id, expected_target_id=expected,
            )
        else:
            # Retry if the source reservation committed before target provisioning.
            provision(target, workspace_id=workspace_id, allocation_id=allocation.pk)
        if allocation.source == WorkspaceGoAllocation.Source.FLEX:
            allocation = extend_flex_allowance(
                target, workspace_id=workspace_id, allocation_id=allocation.pk,
            )
        _publish(target, allocation, scope, epoch, worker_login, publisher_login,
                 delivery_key, inbound_key, initial=False)
        reconcile_open_usage(target, workspace_id=workspace_id, allocation_id=allocation.pk)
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
    _prepare_authority(
        target, allocation, scope, epoch, worker_login, legacy_login, publisher_login,
    )
    freeze_workspace_admission(workspace_id=workspace_id, project_ids=scope, epoch=epoch)
    if not read_workspace_drain(workspace_id=workspace_id, project_ids=scope, epoch=epoch).drained:
        return "draining"
    stage_legacy_outbound_receipts(
        target, workspace_id=workspace_id, project_ids=scope, epoch=epoch,
        expected_target_id=expected,
    )
    _publish(target, allocation, scope, epoch, worker_login, publisher_login,
             delivery_key, inbound_key, initial=True)
    reconcile_open_usage(target, workspace_id=workspace_id, allocation_id=allocation.pk)
    return "activated"


def _prepare_authority(target, allocation, scope, epoch, worker_login, legacy_login,
                       publisher_login):
    workspace_id = allocation.workspace_id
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


def _archived_handoff(target, allocation, scope, worker_login, publisher_login):
    """Require proof of a previously activated, now archived grant member."""
    archived = set(allocation.project_ids) - {str(pk) for pk in scope}
    if not archived:
        return None
    workspace_id = allocation.workspace_id
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        with transaction.atomic(durable=True):
            Account.objects.select_for_update(no_key=True).get(pk=workspace_id, is_active=True)
            projects = dict(Project.objects.filter(
                account_id=workspace_id, is_active=False, pk__in=archived,
            ).values_list("pk", "django_admission_epoch"))
            if len(projects) != len(archived):
                raise GoEscrowConflict("Archived allocation members do not match the workspace.")
            cursor.execute(
                """SELECT p.id, p.delivery_authority_handoff_epoch
                   FROM hookstride_data.projects p
                   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                   JOIN hookstride_data.workspace_intake_grant_projects gp ON gp.project_id=p.id
                   WHERE b.workspace_id=%s AND gp.allocation_id=%s AND p.id=ANY(%s)
                     AND NOT p.active AND p.config_generation>0
                     AND p.paid_pending_allocation_id IS NULL
                     AND p.delivery_authority_epoch=1
                     AND p.delivery_authority_login=to_regrole(%s)::oid
                     AND p.delivery_publisher_login=to_regrole(%s)::oid
                   FOR UPDATE OF p""",
                (workspace_id, allocation.pk, list(projects), worker_login, publisher_login),
            )
            rows = cursor.fetchall()
            epochs = {epoch for pk, epoch in rows if epoch and projects[pk] == epoch}
            if len(rows) != len(projects) or len(epochs) != 1 or any(
                projects[pk] != epoch for pk, epoch in rows
            ):
                raise GoEscrowConflict("Archived Go ownership requires explicit reconciliation.")
            return epochs.pop()


def _require_pristine_additions(additions):
    # Only new, never-metered projects are eligible for this additive path.
    # Previously used Django projects require the historical receipt handoff.
    if (
        Event.objects.filter(endpoint__project_id__in=additions).exists()
        or AcceptanceReceipt.objects.filter(project_id__in=additions).exists()
        or UsageMonthly.objects.filter(project_id__in=additions).filter(
            events_ingested__gt=0,
        ).exists()
        or UsageMonthly.objects.filter(project_id__in=additions, go_events_ingested__gt=0).exists()
    ):
        raise GoEscrowConflict("Existing project history requires a separate handoff.")


def _expand_paid_scope(target, allocation, scope, additions, epoch, worker_login,
                       legacy_login, publisher_login, delivery_key, inbound_key):
    """Add pristine projects or a replacement to the existing grant, without resetting it."""
    workspace_id = allocation.workspace_id
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        # Recheck the already active portion while holding the same target lock.
        cursor.execute(
            """SELECT id, active, delivery_authority_handoff_epoch
               FROM hookstride_data.projects WHERE id=ANY(%s) ORDER BY id FOR UPDATE""",
            (scope,),
        )
        if {
            row[0] for row in cursor.fetchall() if row[1] and row[2] == epoch
        } != set(scope) - additions:
            raise GoEscrowConflict("Go project ownership changed during scope expansion.")
        with transaction.atomic(durable=True):
            projects = _locked_workspace_scope(workspace_id, scope, epoch)
            allocation = _read_allocation(workspace_id, allocation.pk)
            now = timezone.now().astimezone(UTC)
            desired = {str(pk) for pk in scope}
            previous = set(allocation.project_ids)
            existing = {str(pk) for pk in set(scope) - additions}
            subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
            free_replacement = (
                allocation.source == "free" and len(scope) == 1
                and not existing and not subscriptions
                and bool(previous - desired)
            )
            paid_expansion = (
                allocation.source in ("flex", "team") and len(subscriptions) == 1
                and subscriptions[0].pk == allocation.subscription_id
            )
            if (
                not (free_replacement or paid_expansion)
                or not is_fleet_allocation(allocation)
                or allocation.consumed is not None or allocation.refund_seal_requested_at
                or allocation.month != now.date().replace(day=1) or allocation.expires_at <= now
                or not existing <= previous
                or not retained_scope_matches(workspace_id, desired, previous | desired)
                or not allocation_plan_current(allocation, now)
            ):
                raise GoEscrowConflict("Expansion requires the same open fleet reservation.")
            cursor.execute(
                """SELECT allocation_id, allocation_epoch, allocated, expires_at, sealed_at
                   FROM hookstride_data.workspace_intake_grants
                   WHERE workspace_id=%s AND month=%s AND allocation_id=%s FOR UPDATE""",
                (workspace_id, allocation.month, allocation.pk),
            )
            row = cursor.fetchone()
            if row is None or row[4] is not None:
                raise GoEscrowConflict("The target grant is missing or sealed.")
            _validate_grant_identity(allocation, row[:4], allow_flex_lag=True)
            _require_pristine_additions(additions)
            for project_id in additions:
                _configuration(project_id, delivery_key, inbound_key, initial=True)
            for project in projects:
                if project.pk in additions and project.django_admission_epoch is None:
                    project.django_admission_epoch = epoch
                    project.save(update_fields=["django_admission_epoch"])
                elif project.django_admission_epoch != epoch:
                    raise GoEscrowConflict("Existing workspace admission is not fenced.")
            # Source scope is monotone and durable before any new Go membership.
            # A crash leaves the extra projects fenced and retryable, not admitted twice.
            if not desired <= previous:
                allocation.project_ids = sorted(previous | desired)
                allocation.save(update_fields=["project_ids"])
    if allocation.source == WorkspaceGoAllocation.Source.FLEX:
        allocation = extend_flex_allowance(
            target, workspace_id=workspace_id, allocation_id=allocation.pk,
        )
    args = {"workspace_id": workspace_id, "allocation_id": allocation.pk}
    publish_inactive_paid_project_shells(target, **args, project_ids=additions)
    provision(target, **args)
    for project_id in sorted(additions):
        prepare_managed_inbound_project(
            target, **args, project_id=project_id, allow_existing=True,
        )
    _prepare_authority(
        target, allocation, sorted(additions), epoch, worker_login, legacy_login, publisher_login,
    )
    _publish(
        target, allocation, scope, epoch, worker_login, publisher_login,
        delivery_key, inbound_key, initial=False, additions=additions,
    )
    reconcile_open_usage(target, workspace_id=workspace_id, allocation_id=allocation.pk)
    return "activated"


def _publish(target, allocation, scope, epoch, worker_login, publisher_login,
             delivery_key, inbound_key, *, initial, additions=()):
    workspace_id = allocation.workspace_id
    with target.transaction(), target.cursor() as cursor:
        _lock_target_workspace(cursor, workspace_id)
        _require_guards(cursor, worker_login)
        with transaction.atomic(durable=True):
            projects = _locked_workspace_scope(workspace_id, scope, epoch)
            if any(project.django_admission_epoch != epoch for project in projects):
                raise GoEscrowConflict("Django admission is not fenced for this handoff.")
            if (initial or additions) and not _workspace_drain_counts(workspace_id).drained:
                raise GoEscrowConflict("Django delivery is not drained.")
            allocation = _read_allocation(workspace_id, allocation.pk)
            now = timezone.now()
            if (
                allocation.consumed is not None or allocation.refund_seal_requested_at is not None
                or allocation.expires_at <= now or not allocation_plan_current(allocation, now)
                or not retained_scope_matches(workspace_id, scope, allocation.project_ids)
            ):
                raise GoEscrowConflict("The workspace reservation is no longer current.")
            sealed, consumed, expired = _target_grant(cursor, allocation, seal=False)
            if sealed is not None or expired:
                raise GoEscrowConflict("The target grant is sealed or expired.")
            # The grant row is locked: no additional usage can commit until
            # this transaction finishes. Verify the settled baseline before
            # publishing authority, not only after the grant can admit events.
            usage = _grant_usage_delta(
                _target_usage(cursor, workspace_id, allocation.month),
                _prior_month_usage(allocation),
            )
            if not _usage_matches_grant(allocation, consumed, usage):
                raise GoEscrowConflict("Target consumption does not match project counters.")
            retention = {
                "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
                "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
                "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
            }[allocation.source]
            if additions:
                _require_pristine_additions(additions)
            for project_id in scope:
                activating = initial or project_id in additions
                config = _configuration(project_id, delivery_key, inbound_key, initial=activating)
                cursor.execute(
                    """UPDATE hookstride_data.projects p
                       SET active = true, monthly_limit = NULL,
                           config_generation = config_generation + 1,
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
                         )""",
                    (retention, allocation.pk, allocation.epoch, project_id, not activating,
                     epoch, worker_login, publisher_login, workspace_id, allocation.pk),
                )
                if cursor.rowcount != 1:
                    raise GoEscrowConflict("Project worker or grant authority changed.")
                cursor.execute(
                    """UPDATE hookstride_data.managed_inbound_authority
                       SET prepared_allocation_id=NULL, expires_at=%s
                       WHERE project_id=%s AND
                         ((%s AND prepared_allocation_id=%s)
                           OR (NOT %s AND prepared_allocation_id IS NULL))""",
                    (allocation.expires_at, project_id, activating, allocation.pk, activating),
                )
                if cursor.rowcount != 1:
                    raise GoEscrowConflict("Inbound authority changed.")
                sync_api_keys(cursor, project_id, config.keys)
                if settings.GO_FLEET_HISTORY_KEY:
                    token = fleet_history_token(settings.GO_FLEET_HISTORY_KEY, project_id)
                    sync_history_key(cursor, project_id, history_key_digest(token, project_id))
                sync_destinations(cursor, project_id, config.destinations)
                sync_destination_delivery(
                    cursor, project_id, config.delivery, config.delivery_replay_policies,
                )
                if not sync_inbound_sources(cursor, project_id, config.inbound):
                    raise GoEscrowConflict("An inbound source belongs to another project.")
            # A successor becomes spendable only after every current project's
            # keys, entitlements and inbound/delivery authority are committed.
            cursor.execute(
                """UPDATE hookstride_data.workspace_intake_grants SET admission_ready=true
                   WHERE allocation_id=%s AND allocation_epoch=%s AND sealed_at IS NULL""",
                (allocation.pk, allocation.epoch),
            )
            if cursor.rowcount != 1:
                raise GoEscrowConflict("The grant changed before activation.")
