"""Resolve exact, expiring intents using the existing scoped fleet publisher."""

import logging
from datetime import timedelta

import psycopg
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError, transaction
from django.utils import timezone
from psycopg.pq import TransactionStatus
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import AccountMembership, ControlToken
from apps.destinations.models import ReceiverDispositionIntent
from apps.destinations.receiver_disposition import (
    destination_receiver_auth,
    destination_receiver_fingerprint,
    validate_disposition_session,
)
from apps.webhooks.models import Endpoint, Project

_log = logging.getLogger(__name__)
_BATCH = 12
_REJECTED = frozenset(
    {
        "conflict",
        "confirmation_expired",
        "scope_changed",
        "receiver_changed",
        "not_held",
        "receiver_paused",
        "wire_contract_unproven",
        "auth_contract_changed",
        "retry_budget_exhausted",
    }
)


def _retire(intent, reason):
    intent.state, intent.reason = "rejected", reason
    intent.save(update_fields=["state", "reason"])


def _status_from_target(cursor, project, workspace, intent):
    cursor.execute(
        """SELECT action,receiver_generation FROM hookstride_data.receiver_disposition_receipts
           WHERE (project_id,destination_id,event_id,request_id,workspace_id,handoff_epoch)
               =(%s,%s,%s,%s,%s,%s)""",
        (
            project,
            intent.endpoint_id,
            intent.event_id,
            intent.request_id,
            workspace,
            intent.handoff_epoch,
        ),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return "applied" if row == (intent.action, intent.receiver_generation) else "conflict"


def _apply_receiver_intent(target, workspace, scope, epoch, intent_id):
    # Source row locks survive until the target transaction commits. A crash
    # after the Go commit is reconciled by the scoped immutable receipt.
    with transaction.atomic(durable=True):
        lock_workspace(workspace, require_active=True)
        intent = (
            ReceiverDispositionIntent.objects.select_for_update(skip_locked=True)
            .filter(
                pk=intent_id,
                endpoint__project_id__in=scope,
                endpoint__project__account_id=workspace,
                state="pending",
            )
            .first()
        )
        if intent is None or intent.check_after > timezone.now():
            return
        endpoint = (
            Endpoint.objects.select_for_update()
            .filter(
                pk=intent.endpoint_id,
                project_id__in=scope,
                project__account_id=workspace,
                transport=Endpoint.Transport.HTTP,
            )
            .first()
        )
        if endpoint is None:
            _retire(intent, "scope_changed")
            return
        project = (
            Project.objects.select_for_update()
            .filter(
                id=endpoint.project_id,
                account_id=workspace,
                environment=Project.Environment.PRODUCTION,
            )
            .first()
        )
        if project is None:
            _retire(intent, "scope_changed")
            return
        with target.transaction(), target.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '2s'")
            cursor.execute("SET LOCAL lock_timeout = '500ms'")
            outcome = _status_from_target(cursor, project.pk, workspace, intent)
            if outcome is None:
                if intent.expires_at <= timezone.now():
                    _retire(intent, "confirmation_expired")
                    return
                if (
                    not project.is_active
                    or intent.handoff_epoch != epoch
                    or project.django_admission_epoch != epoch
                ):
                    _retire(intent, "scope_changed")
                    return
                member = (
                    AccountMembership.objects.select_for_update()
                    .filter(
                        account_id=workspace,
                        user_id=intent.actor_id,
                        is_active=True,
                    )
                    .first()
                )
                token = (
                    ControlToken.objects.select_for_update()
                    .select_related("user")
                    .filter(
                        pk=intent.token_id,
                        user_id=intent.actor_id,
                    )
                    .first()
                )
                if member is None:
                    _retire(intent, "authorization_changed")
                    return
                try:
                    validate_disposition_session(token, member, locked=True)
                except AuthenticationFailed, PermissionDenied:
                    _retire(intent, "authorization_changed")
                    return
                if (
                    destination_receiver_fingerprint(endpoint) != bytes(intent.receiver_digest)
                    or (intent.action == "retarget" and not endpoint.is_active)
                    or destination_receiver_auth(endpoint, locked=True) != intent.receiver_auth
                ):
                    _retire(intent, "receiver_changed")
                    return
                cursor.execute(
                    """SELECT hookstride_data.apply_receiver_disposition(
                       %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        project.pk,
                        workspace,
                        epoch,
                        endpoint.pk,
                        intent.event_id,
                        intent.request_id,
                        intent.action,
                        intent.receiver_generation,
                        bytes(intent.receiver_digest),
                        intent.receiver_auth,
                        min(intent.expires_at, token.expires_at),
                    ),
                )
                outcome = cursor.fetchone()[0]
        # Do not convert a transport/database exception into a rejection:
        # the target may have committed and will provide its existing receipt.
        if outcome == "applied":
            intent.state, intent.reason = "applied", ""
            intent.save(update_fields=["state", "reason"])
        elif outcome in _REJECTED:
            _retire(intent, outcome)
        elif outcome == "busy":
            intent.check_after = timezone.now() + timedelta(seconds=15)
            intent.save(update_fields=["check_after"])


def publish_receiver_dispositions(target, workspace, scope, epoch):
    """Bound a regular refresh to the exact already published project scope."""
    if not target.autocommit or target.info.transaction_status != TransactionStatus.IDLE:
        # This contract requires an independent committed target transaction.
        return
    intents = list(
        ReceiverDispositionIntent.objects.filter(
            endpoint__project__account_id=workspace,
            endpoint__project_id__in=scope,
            state="pending",
            check_after__lte=timezone.now(),
        )
        .order_by("check_after", "pk")
        .values_list("pk", flat=True)[:_BATCH]
    )
    for intent in intents:
        try:
            _apply_receiver_intent(target, workspace, scope, epoch, intent)
        except psycopg.Error, DatabaseError, PermissionDenied, ObjectDoesNotExist:
            _log.warning("Scoped receiver disposition remains unconfirmed")
