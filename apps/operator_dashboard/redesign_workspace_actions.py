"""Scoped operator credits written under the same lock as actual admission."""

from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response

from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import (
    active_paid_subscriptions,
    flex_credits,
    workspace_entitlement,
)
from apps.controlplane.models import BillingRefund, ProjectSubscription
from apps.support.api import safe_text
from apps.webhooks.models import Account, Project
from apps.webhooks.usage import current_period_start

from .desk import StaffOpsView, audit
from .models import OpsFlexGrant, OpsFreeQuotaOverride
from .redesign_operations import ExactInput, _input, _supervisor

MAX_GRANT_UNITS = 500_000
MAX_BALANCE_UNITS = 2_147_483_647


class WorkspaceAction(ExactInput):
    workspaceId = serializers.UUIDField()
    requestId = serializers.UUIDField()
    action = serializers.ChoiceField(choices=("grant_flex_credits",))
    amount = serializers.IntegerField(min_value=1, max_value=MAX_GRANT_UNITS)
    reason = serializers.CharField(max_length=500)


class FreeQuotaAction(ExactInput):
    workspaceId = serializers.UUIDField()
    requestId = serializers.UUIDField()
    action = serializers.ChoiceField(choices=("override_monthly_quota",))
    amount = serializers.IntegerField(min_value=1, max_value=MAX_BALANCE_UNITS)
    expectedQuota = serializers.IntegerField(min_value=0, max_value=MAX_BALANCE_UNITS)
    month = serializers.DateField()
    reason = serializers.CharField(max_length=500)


def _quota_receipt(change):
    return Response({
        "id": str(change.request_id),
        "workspaceId": str(change.workspace_id),
        "action": "override_monthly_quota",
        "quota": change.new_quota,
        "previousQuota": change.old_quota,
        "quotaMonth": change.month,
        "createdAt": change.created_at,
    })


def _receipt(grant):
    return Response({
        "id": str(grant.request_id),
        "workspaceId": str(grant.workspace_id),
        "action": "grant_flex_credits",
        "amount": grant.units,
        "balanceAfterGrant": grant.balance_after,
        "createdAt": grant.created_at,
    })


def _conflict(detail):
    return Response({"detail": detail}, status=409)


class OpsWorkspaceActionView(StaffOpsView):
    def post(self, request, slug):
        _supervisor(request)
        requested = request.data.get("action") if isinstance(request.data, dict) else None
        if requested in ("suspend_workspace", "restore_workspace"):
            from .redesign_runtime_holds import change_workspace_hold

            return change_workspace_hold(request, slug)
        if requested == "override_monthly_quota":
            return self._override_quota(request, slug)
        data = _input(WorkspaceAction, request)
        reason = safe_text(data["reason"])
        with transaction.atomic():
            workspace = get_object_or_404(
                Account.objects.select_for_update(no_key=True), pk=data["workspaceId"], slug=slug,
            )
            previous = OpsFlexGrant.objects.filter(
                workspace=workspace, request_id=data["requestId"],
            ).first()
            if previous:
                if (
                    previous.units != data["amount"] or previous.reason != reason
                    or previous.actor_id != request.user.pk
                ):
                    return _conflict("Request ID has already been used.")
                return _receipt(previous)
            if not workspace.is_active:
                return _conflict("The workspace is inactive.")
            if not _django_authoritative(workspace):
                return _conflict("The workspace needs a Go-aware credit grant.")
            paid = list(
                active_paid_subscriptions(workspace.pk).select_for_update(of=("self",))[:2],
            )
            if (
                len(paid) != 1 or paid[0].plan_code != "flex"
                or not paid[0].project.is_active
                or _has_external_billing(workspace)
            ):
                return _conflict("An active, unambiguous Flex subscription is required.")
            subscription = paid[0]
            if BillingRefund.objects.filter(
                billing_record__subscription=subscription, requires_review=True,
            ).exists():
                return _conflict("The workspace has a refund awaiting reconciliation.")
            balance = flex_credits(subscription) + data["amount"]
            if balance > MAX_BALANCE_UNITS:
                return _conflict("The balance exceeds the supported limit.")
            subscription.metadata = {**subscription.metadata, "flex_credits": balance}
            subscription.save(update_fields=["metadata", "updated_at"])
            grant = OpsFlexGrant.objects.create(
                workspace=workspace, subscription_id=subscription.pk,
                request_id=data["requestId"], units=data["amount"],
                balance_after=balance, reason=reason, actor_id=request.user.pk,
            )
            audit(request.user, workspace, "workspace.credits_granted")
            return _receipt(grant)


    def _override_quota(self, request, slug):
        data = _input(FreeQuotaAction, request)
        reason = safe_text(data["reason"])
        with transaction.atomic():
            workspace = get_object_or_404(
                Account.objects.select_for_update(no_key=True), pk=data["workspaceId"], slug=slug,
            )
            previous = OpsFreeQuotaOverride.objects.filter(
                workspace=workspace, request_id=data["requestId"],
            ).first()
            if previous:
                if (
                    previous.new_quota != data["amount"]
                    or previous.old_quota != data["expectedQuota"]
                    or previous.month != data["month"] or previous.reason != reason
                    or previous.actor_id != request.user.pk
                ):
                    return _conflict("Request ID has already been used.")
                return _quota_receipt(previous)
            if data["month"] != current_period_start():
                return _conflict("The usage period changed. Refresh before overriding the quota.")
            if not workspace.is_active or not _django_authoritative(workspace):
                return _conflict("An active Django-authoritative workspace is required.")
            project = Project.objects.filter(
                account=workspace, is_active=True, environment=Project.Environment.PRODUCTION,
            ).order_by("pk").first()
            if not project or _has_external_billing(workspace):
                return _conflict("An active direct-billed Free project is required.")
            entitlement = workspace_entitlement(project)
            if entitlement.plan != "free" or entitlement.flex_suspended:
                return _conflict("This override is only available for the Free allowance.")
            if entitlement.monthly_limit != data["expectedQuota"]:
                return _conflict("Quota changed. Refresh the workspace before changing it.")
            workspace.ops_free_quota = data["amount"]
            workspace.ops_free_quota_month = data["month"]
            workspace.save(update_fields=["ops_free_quota", "ops_free_quota_month", "updated_at"])
            change = OpsFreeQuotaOverride.objects.create(
                workspace=workspace, request_id=data["requestId"], month=data["month"],
                old_quota=data["expectedQuota"], new_quota=data["amount"],
                reason=reason, actor_id=request.user.pk,
            )
            audit(request.user, workspace, "workspace.quota_override")
            return _quota_receipt(change)


def _has_external_billing(workspace):
    return ProjectSubscription.objects.filter(
        project__account=workspace,
        provider__in=(ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI),
    ).exists()


def _django_authoritative(workspace):
    projects = Project.objects.filter(account=workspace)
    if projects.filter(django_admission_epoch__isnull=False).exists():
        return False
    if pilot := settings.GO_DASHBOARD_PROJECT_ID:
        try:
            if projects.filter(pk=UUID(pilot)).exists():
                return False
        except ValueError:
            return False
    return not WorkspaceGoAllocation.objects.filter(
        workspace=workspace, consumed__isnull=True,
    ).exists()
