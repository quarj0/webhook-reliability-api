"""Explicit coordinator for an already-authorized Go workspace suspension."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from django.db import transaction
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


def _locked_request(workspace_id, request_id, target_id):
    try:
        _require_admission_guards()
    except AdmissionFreezeConflict as exc:
        raise HoldPublicationUnavailable("Django admission is not guarded.") from exc
    account = Account.objects.select_for_update(no_key=True).filter(pk=workspace_id).first()
    intent = OpsGoWorkspaceHoldRequest.objects.filter(
        workspace_id=workspace_id, request_id=request_id, target_id=target_id,
    ).first() if account else None
    if intent is None:
        raise HoldPublicationUnavailable("No matching Ops workspace request.")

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
    if intent.coordinated_at is None:
        if not account.is_active or hold is not None:
            raise HoldPublicationUnavailable("Another operation already holds this workspace.")
    elif account.is_active or hold is None or hold.pk != intent.django_hold_id:
        raise HoldPublicationUnavailable("Django hold changed; reconcile the request.")
    return account, intent, SuspensionBinding(
        request_id, workspace_id, target_id, allocation.pk, allocation.epoch,
        intent.handoff_epoch, scope, intent.created_at + REQUEST_LIFETIME,
    )


def _commit_go(target, binding, delivery_epoch):
    if target.info.transaction_status != TransactionStatus.IDLE:
        raise HoldPublicationUnavailable("Go workspace hold needs its own transaction boundary.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL synchronous_commit = on")
        cursor.execute(
            """SELECT hold_version,fenced_at FROM hookstride_data.workspace_ops_hold_publish(
              %s,%s,%s,%s,%s,%s,%s,0,true,%s,%s)""",
            (binding.target_id, binding.workspace_id, list(binding.project_ids),
             binding.allocation_id, binding.allocation_epoch, delivery_epoch, binding.handoff_epoch,
             binding.request_id, binding.expires_at),
        )
        row = cursor.fetchone()
        if (
            row is None or row[0] != 1 or not isinstance(row[1], datetime)
            or timezone.is_naive(row[1]) or row[1] >= binding.expires_at
        ):
            raise HoldPublicationUnavailable("Go returned no matching workspace fence receipt.")
    return row


def coordinate_workspace_suspension(target, *, workspace_id, request_id, target_id, delivery_epoch):
    if not all(isinstance(v, UUID) and v.int for v in (workspace_id, request_id, target_id)):
        raise HoldPublicationUnavailable("Nonzero UUID scope is required.")
    if type(delivery_epoch) is not int or not 0 < delivery_epoch < 2**63:
        raise HoldPublicationUnavailable("A valid pinned delivery epoch is required.")

    # Do not hold Django rows across Go RPC: escrow provisioning takes
    # Go locks before Django locks. No cancellation path can drop the intent.
    with transaction.atomic(durable=True):
        _, _, binding = _locked_request(workspace_id, request_id, target_id)
    version, fenced_at = _commit_go(target, binding, delivery_epoch)
    # Go is committed first. If this phase fails, the Go fence is kept;
    # an identical command can read the same receipt and reconcile it.
    with transaction.atomic(durable=True):
        account, intent, current = _locked_request(workspace_id, request_id, target_id)
        if current != binding:
            raise HoldPublicationUnavailable("Go fenced the workspace, but Django scope changed.")
        if intent.coordinated_at is not None:
            if (intent.go_hold_version, intent.go_fenced_at, intent.delivery_epoch) != (
                version, fenced_at, delivery_epoch,
            ):
                raise HoldPublicationUnavailable("Recorded workspace fence receipt does not match.")
            return version
        hold = DjangoDeliveryHold.objects.create(workspace=account)
        account.is_active = False
        account.save(update_fields=["is_active", "updated_at"])
        intent.go_fenced_at = fenced_at
        intent.go_hold_version = version
        intent.delivery_epoch = delivery_epoch
        intent.django_hold_id = hold.pk
        intent.coordinated_at = timezone.now()
        intent.save(update_fields=[
            "go_fenced_at", "go_hold_version", "delivery_epoch", "django_hold_id", "coordinated_at",
        ])
    return version
