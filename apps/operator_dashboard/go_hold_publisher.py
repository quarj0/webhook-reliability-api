"""Explicit Go publisher path. Never import it into request handlers."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from psycopg.pq import TransactionStatus

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import Account, Endpoint, Project

from .go_hold_requests import REQUEST_LIFETIME
from .models import OpsGoDestinationHoldRequest


class HoldPublicationUnavailable(Exception):
    """The requested publication could not be confirmed safely."""


@dataclass(frozen=True)
class PendingDestinationHold:
    intent_id: int
    workspace_id: UUID
    project_id: UUID
    destination_id: UUID
    target_id: UUID
    allocation_id: UUID
    allocation_epoch: int
    handoff_epoch: UUID
    request_id: UUID
    expires_at: datetime
    action: str
    expected_hold_version: int


def _read_locked(workspace_id, request_id, target_id):
    # Same lock order as the HTTP action. Do not hold these locks across a
    # target call: the normal commissioning process can lock Go before Django.
    workspace = Account.objects.select_for_update(no_key=True).filter(
        pk=workspace_id, is_active=True,
    ).first()
    binding = OpsGoDestinationHoldRequest.objects.filter(
        workspace_id=workspace_id, request_id=request_id, target_id=target_id,
    )
    intent = binding.first() if workspace else None
    if intent is None:
        raise HoldPublicationUnavailable("No scoped Go destination pause request was found.")
    project = Project.objects.select_for_update(no_key=True).filter(
        pk=intent.project_id, account_id=workspace_id, is_active=True,
        environment=Project.Environment.PRODUCTION, django_admission_epoch=intent.handoff_epoch,
    ).first()
    destination = Endpoint.objects.select_for_update(of=("self",)).filter(
        pk=intent.destination_id, project_id=intent.project_id,
        transport=Endpoint.Transport.HTTP,
    ).first() if project else None
    now = timezone.now().astimezone(UTC)
    allocation = WorkspaceGoAllocation.objects.select_for_update().filter(
        pk=intent.allocation_id, workspace_id=workspace_id, target_id=target_id,
        epoch=intent.allocation_epoch, month=now.date().replace(day=1), expires_at__gt=now,
        consumed__isnull=True, refund_seal_requested_at__isnull=True,
    ).first() if destination else None
    if allocation is None or str(intent.project_id) not in allocation.project_ids:
        raise HoldPublicationUnavailable("The Go destination pause authority changed.")
    intent = binding.select_for_update().filter(
        pk=intent.pk, project_id=project.pk, destination_id=destination.pk,
        allocation_id=allocation.pk, allocation_epoch=allocation.epoch,
        handoff_epoch=project.django_admission_epoch,
    ).first()
    if intent is None:
        raise HoldPublicationUnavailable("The Go destination pause binding changed.")
    return intent, PendingDestinationHold(
        intent.pk, workspace_id, project.pk, destination.pk, target_id, allocation.pk,
        allocation.epoch, intent.handoff_epoch, request_id, intent.created_at + REQUEST_LIFETIME,
        intent.action, intent.expected_hold_version,
    )


def _commit_on_target(target, pending, delivery_epoch):
    if target.info.transaction_status != TransactionStatus.IDLE:
        raise HoldPublicationUnavailable("Go pause requires a direct transaction boundary.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '4s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL synchronous_commit = on")
        if pending.action == OpsGoDestinationHoldRequest.Action.PAUSE:
            query = """SELECT hold_version, fenced_at
                       FROM hookstride_data.destination_ops_pause_publish(
                       %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
        elif pending.action == OpsGoDestinationHoldRequest.Action.RESUME:
            query = """SELECT hold_version, fenced_at
                       FROM hookstride_data.destination_ops_resume_publish(
                       %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
        else:
            raise HoldPublicationUnavailable("No supported Go hold action was recorded.")
        cursor.execute(
            query,
            (pending.target_id, pending.workspace_id, pending.project_id, pending.destination_id,
             delivery_epoch, pending.allocation_id, pending.allocation_epoch, pending.handoff_epoch,
             pending.expected_hold_version, pending.request_id, pending.expires_at),
        )
        result = cursor.fetchone()
        if (
            result is None or result[0] != pending.expected_hold_version + 1
            or not isinstance(result[1], datetime)
            or timezone.is_naive(result[1]) or result[1] >= pending.expires_at
        ):
            raise HoldPublicationUnavailable("Go returned no matching durable pause receipt.")
    # Do not expose the row until the outermost Go transaction has committed.
    return result


def publish_destination_hold(target, *, workspace_id, request_id, target_id, delivery_epoch):
    if not all(isinstance(value, UUID) for value in (workspace_id, request_id, target_id)):
        raise HoldPublicationUnavailable("Explicit UUID scope is required.")
    if type(delivery_epoch) is not int or not 0 < delivery_epoch < 2**63:
        raise HoldPublicationUnavailable("A valid pinned delivery epoch is required.")
    with transaction.atomic(durable=True):
        _, pending = _read_locked(workspace_id, request_id, target_id)

    # The same exact call confirms a previously committed request after lost
    # acknowledgement, even after the request deadline. Go prohibits a new
    # write after that deadline. There is no cross-database atomic commit.
    version, fenced_at = _commit_on_target(target, pending, delivery_epoch)

    with transaction.atomic(durable=True):
        intent, current = _read_locked(workspace_id, request_id, target_id)
        if current != pending:
            raise HoldPublicationUnavailable("Go committed a fence but local authority changed.")
        if intent.fence_confirmed_at is not None:
            recorded = (
                intent.fence_version, intent.fence_confirmed_at, intent.confirmed_delivery_epoch,
            )
            if recorded != (version, fenced_at, delivery_epoch):
                raise HoldPublicationUnavailable("The recorded Go pause receipt does not match.")
        else:
            intent.fence_version = version
            intent.fence_confirmed_at = fenced_at
            intent.confirmed_delivery_epoch = delivery_epoch
            intent.save(update_fields=[
                "fence_version", "fence_confirmed_at", "confirmed_delivery_epoch",
            ])
    return version
