"""Owner-scoped workspace settings independent of project existence."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.renewal import cancel_workspace_team_renewal
from apps.billing.workspace_entitlements import workspace_project_allowance
from apps.controlplane.account_erasure import unsettled_billing
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent, WorkspaceInvitation
from apps.webhooks.models import Account
from apps.workspaces.api_views import _locked_admin


class WorkspaceRenameSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)

    def validate_name(self, value):
        if not value.isprintable():
            raise serializers.ValidationError("Use a printable workspace name.")
        return value


class WorkspaceDeleteSerializer(serializers.Serializer):
    confirmation_name = serializers.CharField(max_length=120, trim_whitespace=False)


def membership_for(user, account_id):
    return get_object_or_404(
        AccountMembership.objects.select_related("account"),
        user=user, account_id=account_id, is_active=True, account__is_active=True,
    )


def owner_for(user, account_id):
    member = membership_for(user, account_id)
    if member.role != AccountMembership.Role.OWNER:
        raise PermissionDenied("Only workspace owners can change workspace settings.")
    return member


def workspace_details(member):
    return {
        "id": str(member.account_id),
        "name": member.account.name,
        "role": member.role,
        "project_allowance": workspace_project_allowance(member.account_id).as_dict(),
    }


class WorkspaceSettingsView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, account_id):
        return Response(workspace_details(membership_for(request.user, account_id)))

    @extend_schema(request=WorkspaceRenameSerializer, responses={200: dict})
    @transaction.atomic
    def patch(self, request, account_id):
        owner_for(request.user, account_id)
        member = _locked_admin(request, account_id)
        if member.role != AccountMembership.Role.OWNER:
            raise PermissionDenied("Only workspace owners can change workspace settings.")
        serializer = WorkspaceRenameSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        old_name = member.account.name
        member.account.name = serializer.validated_data["name"]
        member.account.save(update_fields=["name", "updated_at"])
        WorkspaceAuditEvent.objects.create(
            account_id=account_id, actor=request.user, action="workspace.renamed",
            metadata={"previous_name": old_name},
        )
        return Response(workspace_details(member))

    @extend_schema(request=WorkspaceDeleteSerializer, responses={204: None})
    @transaction.atomic
    def delete(self, request, account_id):
        owner_for(request.user, account_id)
        member = _locked_admin(request, account_id)
        if member.role != AccountMembership.Role.OWNER:
            raise PermissionDenied("Only workspace owners can change workspace settings.")
        serializer = WorkspaceDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data["confirmation_name"] != member.account.name:
            raise ValidationError({"confirmation_name": "Enter the exact workspace name."})
        if unsettled_billing([account_id]):
            raise ValidationError(
                "Resolve pending payments, refunds or delivery allocations first."
            )
        cancel_workspace_team_renewal(account_id)
        now = timezone.now()
        # Retire the organization, not the identity. Keep the audit and billing
        # history and use the same account-active fence as account erasure.
        Account.objects.filter(pk=account_id).update(is_active=False, updated_at=now)
        WorkspaceInvitation.objects.filter(
            account_id=account_id, accepted_at__isnull=True, revoked_at__isnull=True,
        ).update(revoked_at=now)
        WorkspaceAuditEvent.objects.create(
            account_id=account_id, actor=request.user, action="workspace.deleted",
            subject=str(account_id),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
