"""Workspace Control API. Memberships and invitations are always account-scoped."""

from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, Throttled
from rest_framework.response import Response

from apps.billing.workspace_entitlements import can_invite, lock_workspace, require_team_invitations
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    UserMFA,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.security.mfa import check_code
from apps.security.passwordless import accept_invitation, email_address, send_invitation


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


class TransferOwnerSerializer(serializers.Serializer):
    member_id = serializers.UUIDField()
    confirm_email = serializers.EmailField(max_length=150)
    code = serializers.CharField(min_length=6, max_length=32, trim_whitespace=True)


class AcceptInvitationSerializer(serializers.Serializer):
    token = serializers.CharField(min_length=20, max_length=128)


def _invitation_origin(request):
    frontend = getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "")
    parsed = urlsplit(frontend)
    if parsed.scheme == "https" and parsed.netloc and not parsed.username:
        return frontend.rstrip("/")
    return request.build_absolute_uri("/").rstrip("/")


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


def _fresh_admin(request, account_id, membership_id):
    # Revalidate original bearer, not a stale user or token object.
    verified = ControlPlaneTokenAuthentication().authenticate(request)
    if (verified is None or verified[0].pk != request.user.pk
            or verified[1].pk != getattr(request.auth,"pk",None)):
        raise AuthenticationFailed("Session expired or revoked.")
    member = _admin(verified[0],account_id)
    if member.pk != membership_id:
        raise AuthenticationFailed("Workspace membership changed.")
    return member


def _locked_admin(request, account_id):
    # User -> workspace -> actor membership -> token, stable across scoped
    # resources and ownership transfer. SAML/device tokens remain denied by
    # the existing production authentication class until commissioned.
    first = _admin(request.user,account_id)
    if not get_user_model().objects.select_for_update(no_key=True).filter(
        pk=request.user.pk,is_active=True,
    ).exists():
        raise AuthenticationFailed("Session expired or revoked.")
    lock_workspace(account_id, require_active=True)
    member = get_object_or_404(
        AccountMembership.objects.select_related("account").select_for_update(of=("self",)),
        pk=first.pk,user_id=request.user.pk,account_id=account_id,is_active=True,
        account__is_active=True,
    )
    if member.role not in (AccountMembership.Role.OWNER,AccountMembership.Role.ADMIN):
        raise PermissionDenied("Workspace admin privileges required.")
    token = ControlToken.objects.select_for_update(no_key=True).filter(
        pk=getattr(request.auth,"pk",None),user_id=request.user.pk,
    ).first()
    if token is None:
        raise AuthenticationFailed("Session expired or revoked.")
    return _fresh_admin(request,account_id,member.pk)


class WorkspaceTeamView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, account_id):
        member = _admin(request.user, account_id)
        members = AccountMembership.objects.select_related("user").filter(
            account=member.account, is_active=True
        ).annotate(
            totp_enabled=Exists(UserMFA.objects.filter(
                user_id=OuterRef("user_id"), confirmed_at__isnull=False,
            )),
        )
        invitations = WorkspaceInvitation.objects.filter(
            account=member.account,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).order_by("-created_at")[:50]
        result = {
                "account": {"id": str(member.account_id), "name": member.account.name},
                "role": member.role,
                "can_invite": can_invite(member.account_id),
                "members": [
                    {
                        "id": str(item.pk),
                        "email": item.user.email,
                        "name": item.user.get_full_name().strip(),
                        "totp_enabled": item.totp_enabled,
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
        current=_fresh_admin(request,account_id,member.pk)
        if current.role!=member.role:
            raise PermissionDenied("Workspace admin privileges changed.")
        return Response(result,headers={"Cache-Control":"private, no-store"})

    @extend_schema(request=InviteSerializer, responses={201: dict})
    @transaction.atomic
    def post(self, request, account_id):
        member = _locked_admin(request, account_id)
        require_team_invitations(account_id)
        serializer = InviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["role"] == AccountMembership.Role.ADMIN and (
            member.role != AccountMembership.Role.OWNER
        ):
            raise PermissionDenied("Only the owner may invite admins.")
        invitation_origin = _invitation_origin(request)
        _fresh_admin(request,account_id,member.pk)
        invitation = send_invitation(
            account=member.account,
            email=data["email"],
            role=data["role"],
            invited_by=request.user,
            base_url=invitation_origin,
        )
        return Response(
            {"id": str(invitation.pk), "workspace_id": str(member.account_id),
             "expires_at": invitation.expires_at, "sent": True,
             "email_dispatch": "provider_accepted"}, status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "private, no-store"}
        )


class WorkspaceMemberView(ControlPlaneAuthenticatedView):
    @extend_schema(request=MemberUpdateSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, account_id, member_id):
        acting = _locked_admin(request, account_id)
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
        _fresh_admin(request,account_id,acting.pk)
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
        acting = _locked_admin(request, account_id)
        invitation = get_object_or_404(
            WorkspaceInvitation.objects.select_for_update(),
            pk=invite_id,
            account=acting.account,
            accepted_at__isnull=True,
        )
        if (
            invitation.role == AccountMembership.Role.ADMIN
            and acting.role != AccountMembership.Role.OWNER
        ):
            raise PermissionDenied("Only the owner may revoke admin invitations.")
        _fresh_admin(request,account_id,acting.pk)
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
        def authorize(user, invitation):
            original = ControlToken.objects.select_for_update(no_key=True).filter(
                pk=getattr(request.auth,"pk",None),user_id=user.pk,
            ).first()
            verified = ControlPlaneTokenAuthentication().authenticate(request)
            if (original is None or verified is None
                    or (verified[0].pk,verified[1].pk) != (user.pk,original.pk)
                    or email_address(verified[0].email) != email_address(invitation.email)):
                raise AuthenticationFailed("Session expired or revoked.")

        membership = accept_invitation(
            token=serializer.validated_data["token"],
            user=request.user,
            authorize=authorize,
        )
        return Response({"joined": True, "account_id": str(membership.account_id)},
                        headers={"Cache-Control":"private, no-store"})


class WorkspaceResendInvitationView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={201: dict})
    @transaction.atomic
    def post(self, request, account_id, invite_id):
        acting = _locked_admin(request, account_id)
        require_team_invitations(account_id)
        with transaction.atomic():
            old = get_object_or_404(
                WorkspaceInvitation.objects.select_for_update(),
                pk=invite_id,
                account=acting.account,
                accepted_at__isnull=True,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            if (
                old.role == AccountMembership.Role.ADMIN
                and acting.role != AccountMembership.Role.OWNER
            ):
                raise PermissionDenied("Only the owner may resend admin invitations.")
            if AccountMembership.objects.filter(
                account=acting.account,
                user__email__iexact=old.email,
                is_active=True,
            ).exists():
                raise serializers.ValidationError(
                    "This person already belongs to the workspace."
                )
            # A new invitation ID must not reset the cooldown.
            throttle_key = (
                "workspace:invite-resend:"
                + str(acting.account_id)
                + ":"
                + email_address(old.email)
            )
            if not cache.add(throttle_key, True, timeout=60):
                raise Throttled(detail="Please wait before resending this invitation.")
            try:
                _fresh_admin(request,account_id,acting.pk)
                renewed = send_invitation(
                    account=acting.account,
                    email=old.email,
                    role=old.role,
                    invited_by=request.user,
                    base_url=_invitation_origin(request),
                )
            except Exception:
                cache.delete(throttle_key)
                raise
            old.revoked_at = timezone.now()
            old.save(update_fields=["revoked_at"])
            WorkspaceAuditEvent.objects.create(
                account=acting.account,
                actor=request.user,
                action="member.invitation_resent",
                subject=str(renewed.pk),
                metadata={"replaces": str(old.pk)},
            )
        return Response(
            {"id": str(renewed.pk), "workspace_id": str(acting.account_id),
             "expires_at": renewed.expires_at, "sent": True,
             "email_dispatch": "provider_accepted"},
            status=status.HTTP_201_CREATED, headers={"Cache-Control": "private, no-store"},
        )


class WorkspaceTransferOwnerView(ControlPlaneAuthenticatedView):
    @extend_schema(request=TransferOwnerSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, account_id):
        serializer = TransferOwnerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Lock exactly the two involved users in PK order *before* the workspace.
        # Other admins may hold their own user lock while waiting for this
        # workspace, so the subsequent membership lock must not lock joined users.
        if _admin(request.user, account_id).role != AccountMembership.Role.OWNER:
            raise PermissionDenied("Only the current owner can transfer ownership.")
        target_user_id = AccountMembership.objects.filter(
            pk=data["member_id"], account_id=account_id, is_active=True,
        ).values_list("user_id", flat=True).first()
        locked_user_ids = {request.user.pk}
        if target_user_id is not None:
            locked_user_ids.add(target_user_id)
        active_users = set(get_user_model().objects.select_for_update(no_key=True).filter(
            pk__in=locked_user_ids, is_active=True,
        ).order_by("pk").values_list("pk", flat=True))
        _locked_admin(request, account_id)
        # Lock account memberships so concurrent transfer attempts cannot
        # both pass the ownership check using a stale API token.
        members = list(
            AccountMembership.objects.select_for_update(of=("self",))
            .select_related("user", "account")
            .filter(account_id=account_id, account__is_active=True)
            .order_by("pk")
        )
        acting = next(
            (m for m in members if m.user_id == request.user.pk and m.is_active),
            None,
        )
        if acting is None or acting.role != AccountMembership.Role.OWNER:
            raise PermissionDenied("Only the current owner can transfer ownership.")
        owners = [
            m for m in members if m.is_active and m.role == AccountMembership.Role.OWNER
        ]
        if len(owners) != 1:
            raise serializers.ValidationError(
                "Workspace ownership requires administrator review."
            )
        target = next(
            (m for m in members if m.pk == data["member_id"] and m.is_active),
            None,
        )
        if (target is None or target.pk == acting.pk
            or target.user_id != target_user_id or target.user_id not in active_users):
            raise serializers.ValidationError(
                {"member_id": "Choose another active member of this workspace."}
            )
        if email_address(target.user.email) != email_address(data["confirm_email"]):
            raise serializers.ValidationError(
                {"confirm_email": "The confirmation email does not match."}
            )
        # The explicit recipient user lock above serializes this check with
        # self-service provisioning without locking unrelated admins.
        if AccountMembership.objects.filter(
            user_id=target.user_id,
            role=AccountMembership.Role.OWNER,
            is_active=True,
            account__is_active=True,
        ).exclude(account_id=account_id).exists():
            raise serializers.ValidationError(
                "The new owner already owns an active workspace."
            )
        if not UserMFA.objects.filter(
            user=target.user, confirmed_at__isnull=False
        ).exists():
            raise serializers.ValidationError(
                "The new owner must enable an authenticator before transfer."
            )
        # Existing browser tokens alone cannot authorize ownership transfer.
        # A cache-backed counter survives DB transaction rollback on bad codes.
        # Use the owner ID, not an invitation or workspace ID, as the key.
        factor_attempt_key = "workspace:owner-transfer:attempts:" + str(request.user.pk)
        if cache.add(factor_attempt_key, 1, timeout=600):
            attempts = 1
        else:
            try:
                attempts = cache.incr(factor_attempt_key)
            except ValueError:
                cache.set(factor_attempt_key, 1, timeout=600)
                attempts = 1
        if attempts > 5:
            raise Throttled(detail="Too many attempts. Try again later.")
        check_code(request.user, data["code"])
        _fresh_admin(request,account_id,acting.pk)
        cache.delete(factor_attempt_key)
        acting.role = AccountMembership.Role.ADMIN
        target.role = AccountMembership.Role.OWNER
        acting.save(update_fields=["role"])
        target.save(update_fields=["role"])
        WorkspaceAuditEvent.objects.create(
            account=acting.account,
            actor=request.user,
            action="member.owner_transferred",
            subject=str(target.user_id),
            metadata={"previous_owner_id": str(request.user.pk)},
        )
        ControlToken.objects.filter(
            user_id__in=(request.user.pk, target.user_id),
            is_active=True,
        ).update(is_active=False, revoked_at=timezone.now())
        return Response({"transferred": True})
