"""Workspace membership and invitation management with tenant-scoped permissions."""

import uuid

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.controlplane.models import (
    AccountMembership,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.security.passwordless import (
    accept_invitation,
    require_secure_transport,
    send_invitation,
)
from apps.webhooks.models import Project
from apps.workspaces.invite_handoff import mark_invite_accepted


class InviteForm(forms.Form):
    email = forms.EmailField(max_length=150)
    role = forms.ChoiceField(
        choices=[
            (AccountMembership.Role.ADMIN, "Admin"),
            (AccountMembership.Role.DEVELOPER, "Developer"),
            (AccountMembership.Role.CONTRIBUTOR, "Contributor"),
            (AccountMembership.Role.VIEWER, "Viewer"),
        ]
    )


def _manage_membership(request, account_id):
    try:
        account_id = uuid.UUID(str(account_id))
    except TypeError, ValueError:
        raise ValidationError("Invalid workspace.") from None
    return get_object_or_404(
        AccountMembership.objects.select_related("account"),
        user=request.user,
        account_id=account_id,
        is_active=True,
        account__is_active=True,
    )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["GET", "POST"])
def team(request, account_id):
    membership = _manage_membership(request, account_id)
    if membership.role not in (
        AccountMembership.Role.OWNER,
        AccountMembership.Role.ADMIN,
    ):
        return HttpResponseForbidden("Workspace management requires admin access.")
    error = ""
    form = InviteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            require_secure_transport(request)
            role = form.cleaned_data["role"]
            if (
                role == AccountMembership.Role.ADMIN
                and membership.role != AccountMembership.Role.OWNER
            ):
                raise ValidationError("Only owners can invite administrators.")
            send_invitation(
                account=membership.account,
                email=form.cleaned_data["email"],
                role=role,
                invited_by=request.user,
                base_url=request.build_absolute_uri("/").rstrip("/"),
            )
            messages.success(request, "Team invitation sent.")
            return redirect("console-team", account_id=membership.account_id)
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc.detail.get("detail", "Paid plan required.")))
        except ValidationError as exc:
            error = str(exc.detail)
    return render(
        request,
        "dashboard/team.html",
        {
            "form": form,
            "error": error,
            "membership": membership,
            "active_page": "team",
            "project": Project.objects.filter(
                account=membership.account, is_active=True
            ).first(),
            "members": AccountMembership.objects.select_related("user")
            .filter(account=membership.account, is_active=True)
            .order_by("role", "user__email"),
            "invitations": membership.account.invitations.filter(
                accepted_at__isnull=True, revoked_at__isnull=True
            ).order_by("-created_at")[:50],
        },
    )


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["POST"])
@transaction.atomic
def update_member(request, account_id, member_id):
    membership = _manage_membership(request, account_id)
    if membership.role not in (
        AccountMembership.Role.OWNER,
        AccountMembership.Role.ADMIN,
    ):
        return HttpResponseForbidden("Insufficient permissions.")
    require_secure_transport(request)
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(),
        pk=member_id,
        account=membership.account,
    )
    if member.role == AccountMembership.Role.OWNER:
        return HttpResponseForbidden("Owner access requires a dedicated transfer flow.")
    if (
        membership.role != AccountMembership.Role.OWNER
        and member.role == AccountMembership.Role.ADMIN
    ):
        return HttpResponseForbidden("Only owners can manage administrators.")
    role = request.POST.get("role", "")
    if role and role not in {
        AccountMembership.Role.ADMIN,
        AccountMembership.Role.DEVELOPER,
        AccountMembership.Role.CONTRIBUTOR,
        AccountMembership.Role.VIEWER,
    }:
        return HttpResponseForbidden("Invalid role.")
    if (
        role == AccountMembership.Role.ADMIN
        and membership.role != AccountMembership.Role.OWNER
    ):
        return HttpResponseForbidden("Only owners can assign administrators.")
    if request.POST.get("action") == "remove":
        member.is_active = False
        member.save(update_fields=["is_active"])
        # A previously issued invitation must never reactivate a removed member.
        from django.utils import timezone

        WorkspaceInvitation.objects.filter(
            account=membership.account,
            email__iexact=member.user.email,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
        ).update(revoked_at=timezone.now())
        action_name = "member.removed"
    elif request.POST.get("action") == "role" and role:
        member.role = role
        member.save(update_fields=["role"])
        action_name = "member.role_changed"
    else:
        return HttpResponseForbidden("Invalid action.")
    WorkspaceAuditEvent.objects.create(
        account=membership.account,
        actor=request.user,
        action=action_name,
        subject=str(member.user_id),
        metadata={"role": member.role},
    )
    messages.success(request, "Team membership updated.")
    return redirect("console-team", account_id=membership.account_id)


@never_cache
@require_http_methods(["GET", "POST"])
def accept_team_invite(request):
    token = (request.POST.get("token") or request.GET.get("token") or "").strip()
    if not token or len(token) > 128:
        return redirect("console-login")
    if not request.user.is_authenticated:
        request.session["workspace_invite_token"] = token
        return redirect("console-login")
    if request.method == "POST":
        try:
            require_secure_transport(request)
            accept_invitation(token=token, user=request.user)
        except ValidationError as exc:
            return render(
                request,
                "dashboard/invitation.html",
                {
                    "token": token,
                    "error": str(exc.detail),
                },
            )
        mark_invite_accepted(request)
        return redirect("console")
    return render(request, "dashboard/invitation.html", {"token": token, "error": ""})


@never_cache
@login_required(login_url="console-login")
@require_http_methods(["POST"])
@transaction.atomic
def revoke_invite(request, account_id, invite_id):
    membership = _manage_membership(request, account_id)
    if membership.role not in (
        AccountMembership.Role.OWNER,
        AccountMembership.Role.ADMIN,
    ):
        return HttpResponseForbidden("Insufficient permissions.")
    require_secure_transport(request)
    invitation = get_object_or_404(
        WorkspaceInvitation.objects.select_for_update(),
        pk=invite_id,
        account=membership.account,
        accepted_at__isnull=True,
    )
    if invitation.revoked_at is None:
        from django.utils import timezone

        invitation.revoked_at = timezone.now()
        invitation.save(update_fields=["revoked_at"])
        messages.success(request, "Invitation revoked.")
        WorkspaceAuditEvent.objects.create(
            account=membership.account,
            actor=request.user,
            action="member.invitation_revoked",
            subject=str(invitation.pk),
        )
    return redirect("console-team", account_id=membership.account_id)
