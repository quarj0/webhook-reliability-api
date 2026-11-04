"""Workspace Control API. Memberships and invitations are always account-scoped."""

from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    AccountMembership,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.security.passwordless import accept_invitation, send_invitation


class InviteSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=150)
    role = serializers.ChoiceField(
        choices=[
            AccountMembership.Role.ADMIN,
            AccountMembership.Role.DEVELOPER,
            AccountMembership.Role.CONTRIBUTOR,
            AccountMembership.Role.VIEWER,
        ]
    )


class MemberUpdateSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["role", "remove"])
    role = serializers.ChoiceField(
        choices=[
            AccountMembership.Role.ADMIN,
            AccountMembership.Role.DEVELOPER,
            AccountMembership.Role.CONTRIBUTOR,
            AccountMembership.Role.VIEWER,
        ],
        required=False,
    )


class AcceptInvitationSerializer(serializers.Serializer):
    token = serializers.CharField(min_length=20, max_length=128)


def _admin(user, account_id):
    membership = get_object_or_404(
        AccountMembership.objects.select_related("account"),
        user=user,
        account_id=account_id,
        is_active=True,
        account__is_active=True,
    )
    if membership.role not in (
        AccountMembership.Role.OWNER,
        AccountMembership.Role.ADMIN,
    ):
        raise PermissionDenied("Workspace admin privileges required.")
    return membership


class WorkspaceTeamView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, account_id):
        member = _admin(request.user, account_id)
        members = AccountMembership.objects.select_related("user").filter(
            account=member.account, is_active=True
        )
        invitations = WorkspaceInvitation.objects.filter(
            account=member.account,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).order_by("-created_at")[:50]
        return Response(
            {
                "account": {"id": str(member.account_id), "name": member.account.name},
                "role": member.role,
                "members": [
                    {
                        "id": str(item.pk),
                        "email": item.user.email,
                        "role": item.role,
                        "user_id": str(item.user_id),
                    }
                    for item in members
                ],
                "invitations": [
                    {
                        "id": str(item.pk),
                        "email": item.email,
                        "role": item.role,
                        "expires_at": item.expires_at,
                    }
                    for item in invitations
                ],
            }
        )

    @extend_schema(request=InviteSerializer, responses={201: dict})
    def post(self, request, account_id):
        member = _admin(request.user, account_id)
        serializer = InviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["role"] == AccountMembership.Role.ADMIN and (
            member.role != AccountMembership.Role.OWNER
        ):
            raise PermissionDenied("Only the owner may invite admins.")
        frontend = getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "")
        parsed = urlsplit(frontend)
        invitation_origin = (
            frontend
            if parsed.scheme == "https" and parsed.netloc
            else request.build_absolute_uri("/").rstrip("/")
        )
        invitation = send_invitation(
            account=member.account,
            email=data["email"],
            role=data["role"],
            invited_by=request.user,
            base_url=invitation_origin,
        )
        return Response(
            {"id": str(invitation.pk), "sent": True}, status=status.HTTP_201_CREATED
        )


class WorkspaceMemberView(ControlPlaneAuthenticatedView):
    @extend_schema(request=MemberUpdateSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, account_id, member_id):
        acting = _admin(request.user, account_id)
        serializer = MemberUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        target = get_object_or_404(
            AccountMembership.objects.select_for_update(),
            pk=member_id,
            account=acting.account,
            is_active=True,
        )
        if target.role == AccountMembership.Role.OWNER:
            raise PermissionDenied("Owner access requires a transfer flow.")
        if (
            acting.role != AccountMembership.Role.OWNER
            and target.role == AccountMembership.Role.ADMIN
        ):
            raise PermissionDenied("Only owners may manage admins.")
        if data["action"] == "remove":
            target.is_active = False
            target.save(update_fields=["is_active"])
            WorkspaceInvitation.objects.filter(
                account=acting.account,
                email__iexact=target.user.email,
                accepted_at__isnull=True,
                revoked_at__isnull=True,
            ).update(revoked_at=timezone.now())
            action = "member.removed"
        else:
            if "role" not in data:
                raise serializers.ValidationError({"role": "Role is required."})
            if (
                data["role"] == AccountMembership.Role.ADMIN
                and acting.role != AccountMembership.Role.OWNER
            ):
                raise PermissionDenied("Only owners may assign admins.")
            target.role = data["role"]
            target.save(update_fields=["role"])
            action = "member.role_changed"
        WorkspaceAuditEvent.objects.create(
            account=acting.account,
            actor=request.user,
            action=action,
            subject=str(target.user_id),
            metadata={"role": target.role},
        )
        return Response({"updated": True})


class WorkspaceRevokeInvitationView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: dict})
    @transaction.atomic
    def post(self, request, account_id, invite_id):
        acting = _admin(request.user, account_id)
        invitation = get_object_or_404(
            WorkspaceInvitation.objects.select_for_update(),
            pk=invite_id,
            account=acting.account,
            accepted_at__isnull=True,
        )
        if invitation.revoked_at is None:
            invitation.revoked_at = timezone.now()
            invitation.save(update_fields=["revoked_at"])
            WorkspaceAuditEvent.objects.create(
                account=acting.account,
                actor=request.user,
                action="member.invitation_revoked",
                subject=str(invitation.pk),
            )
        return Response({"revoked": True})


class WorkspaceAcceptInvitationView(ControlPlaneAuthenticatedView):
    @extend_schema(request=AcceptInvitationSerializer, responses={200: dict})
    def post(self, request):
        serializer = AcceptInvitationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = accept_invitation(
            token=serializer.validated_data["token"],
            user=request.user,
        )
        return Response({"joined": True, "account_id": str(membership.account_id)})
