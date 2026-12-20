"""Explicit coordinator for an already-authorized Go workspace suspension."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from django.db import connection, transaction
from django.utils import timezone
from psycopg.pq import TransactionStatus

from apps.billing.models import WorkspaceGoAllocation
from apps.events.django_admission import (
    AdmissionFreezeConflict,
    _require_admission_guards,
    _workspace_drain_counts,
)
from apps.webhooks.models import Account, DjangoDeliveryHold, Project

from .go_hold_publisher import HoldPublicationUnavailable
from .go_hold_requests import REQUEST_LIFETIME
from .models import OpsGoWorkspaceHoldRequest


@dataclass(frozen=True)
class SuspensionBinding:
    request_id: UUID
    workspace_id: UUID
    target_id: UUID
    allocation_id: UUID
    allocation_epoch: int
    handoff_epoch: UUID
    project_ids: tuple
    expires_at: datetime
    expected_version: int
    held: bool


def _require_activation_revision_guard():
    # An older application can independently write is_active=False even if it
    # is already false. Do not undo that write just because the Ops row remains.
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE webhooks_account IN ROW EXCLUSIVE MODE")
        cursor.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_trigger t
                JOIN pg_attribute a ON a.attrelid=t.tgrelid AND a.attname='is_active'
                WHERE t.tgrelid='webhooks_account'::regclass
                  AND t.tgname='hookstride_account_activation_revision'
                  AND t.tgfoid=to_regprocedure('hookstride_account_activation_revision()')
                  AND a.attnum=ANY(t.tgattr) AND t.tgtype=19 AND t.tgenabled IN ('O', 'A')
            )
        """)
        if not cursor.fetchone()[0]:
            raise HoldPublicationUnavailable("Workspace activation revision guard unavailable.")


def _locked_request(workspace_id, request_id, target_id, action, delivery_epoch):
    try:
        _require_admission_guards()
        _require_activation_revision_guard()
    except AdmissionFreezeConflict as exc:
        raise HoldPublicationUnavailable("Django admission is not guarded.") from exc
    account = Account.objects.select_for_update(no_key=True).filter(pk=workspace_id).first()
    intent = OpsGoWorkspaceHoldRequest.objects.filter(
        workspace_id=workspace_id, request_id=request_id, target_id=target_id, action=action,
    ).first() if account else None
    if intent is None:
        raise HoldPublicationUnavailable("No matching Ops workspace request.")

    if intent.coordinated_at is not None:
        if delivery_epoch != intent.delivery_epoch:
            raise HoldPublicationUnavailable("Recorded workspace delivery epoch does not match.")
        # A completed retry reads history; it is not a fresh permission to apply.
        return account, intent, None

    projects = list(Project.objects.select_for_update(no_key=True).filter(
        account=account,
    ).order_by("pk").only("pk", "is_active", "environment", "django_admission_epoch"))
    scope = tuple(sorted(p.pk for p in projects if p.is_active))
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.select_for_update().filter(
        pk=intent.allocation_id, workspace=account, target_id=target_id,
        epoch=intent.allocation_epoch, month=now.date().replace(day=1), expires_at__gt=now,
        consumed__isnull=True, refund_seal_requested_at__isnull=True,
    ).first()
    ids = [str(pk) for pk in scope]
    if (
        not 1 <= len(scope) <= 200 or ids != intent.project_ids
        or allocation is None or not isinstance(allocation.project_ids, list)
        or not all(isinstance(pk, str) for pk in allocation.project_ids)
        or sorted(allocation.project_ids) != ids
        or any(p.django_admission_epoch != intent.handoff_epoch for p in projects)
        or any(p.is_active and p.environment != Project.Environment.PRODUCTION for p in projects)
        or not _workspace_drain_counts(account.pk).drained
    ):
        raise HoldPublicationUnavailable("Workspace scope or Django drain evidence changed.")
    intent = OpsGoWorkspaceHoldRequest.objects.select_for_update().get(pk=intent.pk)
    hold = DjangoDeliveryHold.objects.select_for_update().filter(workspace=account).first()
    latest = OpsGoWorkspaceHoldRequest.objects.filter(
        workspace=account, coordinated_at__isnull=False,
    ).order_by("-go_hold_version").first()
    current_version = latest.go_hold_version if latest else 0
    if current_version != intent.expected_hold_version or (latest and (
        latest.allocation_id != allocation.pk or latest.allocation_epoch != allocation.epoch
        or latest.target_id != target_id or latest.handoff_epoch != intent.handoff_epoch
        or latest.project_ids != ids or latest.delivery_epoch != delivery_epoch
    )):
        raise HoldPublicationUnavailable("Workspace version or authority changed.")
    held = action == OpsGoWorkspaceHoldRequest.Action.SUSPEND
    if held:
        if not account.is_active or hold is not None or (
            latest and latest.action != OpsGoWorkspaceHoldRequest.Action.RESTORE
        ):
            raise HoldPublicationUnavailable("Another operation already holds this workspace.")
    elif (
        not latest or latest.action != OpsGoWorkspaceHoldRequest.Action.SUSPEND
        or account.is_active or hold is None or hold.pk != latest.django_hold_id
        or latest.account_activation_revision != account.activation_revision
    ):
        raise HoldPublicationUnavailable("Django hold or activation ownership changed.")
    return account, intent, SuspensionBinding(
        request_id, workspace_id, target_id, allocation.pk, allocation.epoch,
        intent.handoff_epoch, scope, intent.created_at + REQUEST_LIFETIME,
        intent.expected_hold_version, held,
    )


def _commit_go(target, binding, delivery_epoch, before_commit=None):
    if target.info.transaction_status != TransactionStatus.IDLE:
        raise HoldPublicationUnavailable("Go workspace hold needs its own transaction boundary.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL synchronous_commit = on")
        cursor.execute(
            """SELECT hold_version,fenced_at FROM hookstride_data.workspace_ops_hold_publish_v1(
              %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (binding.target_id, binding.workspace_id, list(binding.project_ids),
             binding.allocation_id, binding.allocation_epoch, delivery_epoch, binding.handoff_epoch,
             binding.expected_version, binding.held, binding.request_id, binding.expires_at),
        )
        row = cursor.fetchone()
        if (
            row is None or row[0] != binding.expected_version + 1
            or not isinstance(row[1], datetime)
            or timezone.is_naive(row[1]) or row[1] >= binding.expires_at
        ):
            raise HoldPublicationUnavailable("Go returned no matching workspace fence receipt.")
        if before_commit is not None:
            before_commit()
    return row


def _coordinate_workspace_hold(
    target, *, workspace_id, request_id, target_id, delivery_epoch, action,
):
    if not all(isinstance(v, UUID) and v.int for v in (workspace_id, request_id, target_id)):
        raise HoldPublicationUnavailable("Nonzero UUID scope is required.")
    if type(delivery_epoch) is not int or not 0 < delivery_epoch < 2**63:
        raise HoldPublicationUnavailable("A valid pinned delivery epoch is required.")

    args = (workspace_id, request_id, target_id, action, delivery_epoch)
    with transaction.atomic(durable=True):
        _, intent, binding = _locked_request(*args)
        if binding is None:
            return intent.go_hold_version

    def verify_after_go_query():
        rows = _locked_request(*args)
        if rows[2] is not None and rows[2] != binding:
            raise HoldPublicationUnavailable("Workspace scope changed during coordination.")
        return rows

    def finish(rows, version, fenced_at):
        account, intent, current = rows
        if current is None:
            if (intent.go_hold_version, intent.go_fenced_at) != (version, fenced_at):
                raise HoldPublicationUnavailable("Recorded workspace fence receipt does not match.")
            return version
        if binding.held:
            hold = DjangoDeliveryHold.objects.create(workspace=account)
        else:
            # Preserve the removed hold's identity on the historical receipt.
            hold = DjangoDeliveryHold.objects.get(workspace=account)
        hold_id = hold.pk
        if not binding.held:
            hold.delete()
        account.is_active = not binding.held
        account.save(update_fields=["is_active", "updated_at"])
        account.refresh_from_db(fields=["activation_revision"])
        intent.go_fenced_at = fenced_at
        intent.go_hold_version = version
        intent.delivery_epoch = delivery_epoch
        intent.django_hold_id = hold_id
        intent.account_activation_revision = account.activation_revision
        intent.coordinated_at = timezone.now()
        intent.save(update_fields=[
            "go_fenced_at", "go_hold_version", "delivery_epoch", "django_hold_id",
            "account_activation_revision", "coordinated_at",
        ])
        return version

    if binding.held:
        # Closing Go first remains safe even if the local confirmation fails.
        version, fenced_at = _commit_go(target, binding, delivery_epoch)
        with transaction.atomic(durable=True):
            return finish(verify_after_go_query(), version, fenced_at)

    # Go first is the lock order used by escrow synchronization. Its release
    # stays uncommitted until the locked Django suspension is revalidated.
    # If Go does not commit, Django remains held. If Go commits but the local
    # commit is lost, Django remains held and that same request can reconcile.
    with transaction.atomic(durable=True):
        rows = None

        def check_before_release():
            nonlocal rows
            rows = verify_after_go_query()

        version, fenced_at = _commit_go(target, binding, delivery_epoch, check_before_release)
        if rows is None:
            raise HoldPublicationUnavailable("No locked Django workspace hold was checked.")
        return finish(rows, version, fenced_at)


def coordinate_workspace_suspension(target, **scope):
    return _coordinate_workspace_hold(
        target, action=OpsGoWorkspaceHoldRequest.Action.SUSPEND, **scope,
    )


def coordinate_workspace_restore(target, **scope):
    return _coordinate_workspace_hold(
        target, action=OpsGoWorkspaceHoldRequest.Action.RESTORE, **scope,
    )
