"""Account erasure scope, durable workflows, and protected financial records."""

import hashlib
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import (
    AccountErasure,
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ControlToken,
    EmailChallenge,
    RetainedFinancialRecord,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.destinations.models import StudioDraft, TestingStudioDraft
from apps.ingress.models import (
    EventRoute,
    IncomingMessage,
    IncomingReceipt,
    IncomingRouteReceipt,
    IncomingSource,
    ReferenceBinding,
    ReferenceRegistrationKey,
)
from apps.support.models import (
    SupportActionApproval,
    SupportConversation,
    SupportTicket,
    SupportTicketNote,
)
from apps.webhooks.models import Account, Endpoint, Event, Project


class ErasureBlocked(ValidationError):
    pass


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def workspace_scope(user):
    memberships = AccountMembership.objects.filter(user=user).select_related("account")
    mine = []
    for membership in memberships:
        others = AccountMembership.objects.filter(account_id=membership.account_id).exclude(
            user=user
        )
        if not others.exists():
            if membership.role != AccountMembership.Role.OWNER:
                continue
            mine.append(membership.account_id)
        elif (
            membership.account.is_active
            and membership.role == AccountMembership.Role.OWNER
            and not others.filter(
                role=AccountMembership.Role.OWNER,
                is_active=True,
            ).exists()
        ):
            raise ErasureBlocked(
                "Transfer ownership of shared workspaces before deleting your account."
            )
    return sorted(mine)


def unsettled_go_escrow(accounts, *, allow_bound_go=False):
    allocations = WorkspaceGoAllocation.objects.filter(
        workspace_id__in=accounts, consumed__isnull=True,
    )
    if allow_bound_go:
        # A bound, non-refund grant can be sealed and settled by the erasure
        # processor after the workspace is frozen. Never guess an unbound target.
        allocations = allocations.filter(
            Q(target_id__isnull=True) | Q(refund_seal_requested_at__isnull=False)
        )
    return allocations.exists()


def unsettled_billing(accounts, *, allow_bound_go=False):
    return (
        BillingRecord.objects.filter(
            subscription__project__account_id__in=accounts,
        ).filter(
            Q(status__in=[BillingRecord.Status.PENDING, BillingRecord.Status.UNVERIFIED])
            | Q(status=BillingRecord.Status.FAILED, provider_status="")
        ).exists()
        or BillingRefund.objects.filter(
            billing_record__subscription__project__account_id__in=accounts,
        )
        .exclude(status__in=[BillingRefund.Status.PROCESSED, BillingRefund.Status.FAILED])
        .exists()
        or unsettled_go_escrow(accounts, allow_bound_go=allow_bound_go)
    )


def freeze_account(job):
    """Capture scope and freeze writes in the same transaction as confirmation."""
    user = job.user
    account_ids = list(
        Account.objects.select_for_update()
        .filter(
            memberships__user=user,
        )
        .order_by("id")
        .values_list("id", flat=True)
    )
    accounts = workspace_scope(user)
    if {str(value) for value in accounts} != set(job.workspace_ids) or set(accounts) - set(
        account_ids
    ):
        raise ErasureBlocked("Workspace ownership changed. Request a new deletion link.")
    if unsettled_billing(accounts, allow_bound_go=True):
        raise ErasureBlocked(
            "Resolve pending payments, refunds, or Go allocations before deleting your account."
        )
    projects = list(Project.objects.filter(account_id__in=accounts).values_list("id", flat=True))
    now = timezone.now()
    job.workspace_ids = [str(value) for value in accounts]
    job.project_ids = [str(value) for value in projects]
    job.token_digest = ""
    job.browser_digest = ""
    job.session = None
    job.confirmed_at = now
    job.save()
    Account.objects.filter(id__in=accounts).update(is_active=False)
    Project.objects.filter(account_id__in=accounts, is_active=True).update(
        is_active=False, updated_at=now,
    )
    user.is_active = False
    user.save(update_fields=["is_active"])
    ControlToken.objects.filter(user=user).update(is_active=False, revoked_at=now)
    for draft_model in (StudioDraft, TestingStudioDraft):
        draft_model.objects.filter(
            Q(membership__user=user) | Q(project__account_id__in=accounts),
        ).delete()


def retain_financial_records(accounts):
    payments = BillingRecord.objects.filter(subscription__project__account_id__in=accounts)
    cutoff = timedelta(days=settings.ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS)
    now = timezone.now()
    settlements = payments.filter(
        status__in=[
            BillingRecord.Status.SUCCEEDED,
            BillingRecord.Status.REFUNDED,
        ]
    ).prefetch_related("refunds")
    for payment in settlements.iterator(chunk_size=100):
        refunds = [
            {
                "provider_refund_id": refund.provider_refund_id,
                "amount_minor": refund.amount_minor,
                "currency": refund.currency,
                "status": refund.status,
                "updated_at": refund.updated_at.isoformat(),
            }
            for refund in payment.refunds.all()
            if refund.status == BillingRefund.Status.PROCESSED
        ]
        expiry = (
            max(
                [payment.occurred_at]
                + [
                    refund.updated_at
                    for refund in payment.refunds.all()
                    if refund.status == BillingRefund.Status.PROCESSED
                ]
            )
            + cutoff
        )
        if expiry > now:
            RetainedFinancialRecord.objects.get_or_create(
                payment_id=payment.id,
                defaults={
                    "expires_at": expiry,
                    "details": {
                        "provider": payment.provider,
                        "payment_reference": payment.external_id,
                        "amount_minor": payment.amount_minor,
                        "currency": payment.currency,
                        "status": payment.status,
                        "occurred_at": payment.occurred_at.isoformat(),
                        "refunds": refunds,
                    },
                },
            )
    from apps.alerts.models import NotificationCreditPack, NotificationCreditReservation
    from apps.billing.models import CustomOffer

    # Offers protect both projects and settled quotes. Remove them only after
    # retaining the minimum financial evidence for this erasure scope.
    CustomOffer.objects.filter(project__account_id__in=accounts).delete()
    packs = NotificationCreditPack.objects.filter(record__in=payments)
    NotificationCreditReservation.objects.filter(pack__in=packs).delete()
    packs.delete()
    BillingRefund.objects.filter(billing_record__in=payments).delete()
    payments.delete()


@transaction.atomic
def purge_django(user, accounts, projects):
    sources = IncomingSource.objects.filter(project_id__in=projects)
    endpoints = Endpoint.objects.filter(project_id__in=projects)
    ownership = Q(account_id__in=accounts) | Q(project_id__in=projects) | Q(user=user)
    SupportActionApproval.objects.filter(Q(project_id__in=projects) | Q(user=user)).delete()
    SupportTicketNote.objects.filter(author=user).delete()
    SupportTicket.objects.filter(ownership | Q(email__iexact=user.email)).delete()
    SupportConversation.objects.filter(ownership).delete()
    WorkspaceInvitation.objects.filter(Q(invited_by=user) | Q(email__iexact=user.email)).delete()
    EmailChallenge.objects.filter(email__iexact=user.email).delete()
    WorkspaceAuditEvent.objects.filter(Q(account_id__in=accounts) | Q(actor=user)).delete()

    ReferenceRegistrationKey.objects.filter(
        Q(source__in=sources) | Q(endpoint__in=endpoints)
    ).delete()
    ReferenceBinding.objects.filter(Q(source__in=sources) | Q(endpoint__in=endpoints)).delete()
    EventRoute.objects.filter(Q(source__in=sources) | Q(endpoint__in=endpoints)).delete()
    IncomingRouteReceipt.objects.filter(
        Q(message__source__in=sources) | Q(endpoint__in=endpoints),
    ).delete()
    IncomingMessage.objects.filter(source__in=sources).delete()
    IncomingReceipt.objects.filter(source__in=sources).delete()
    sources.delete()
    Event.objects.filter(endpoint__in=endpoints).delete()
    endpoints.delete()
    retain_financial_records(accounts)
    Account.objects.filter(id__in=accounts).delete()
    user.delete()


def expired_challenges():
    return AccountErasure.objects.filter(confirmed_at__isnull=True, expires_at__lte=timezone.now())
