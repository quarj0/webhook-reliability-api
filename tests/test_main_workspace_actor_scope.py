"""Actual current workspace actor scope for existing invitation/member mutations."""
from datetime import timedelta
from threading import Thread
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceInvitation
from apps.security.mfa import start_enrollment
from apps.security.passwordless import verified_user
from apps.webhooks.models import Account
from apps.workspaces import api_views
from tests.project_fixtures import grant_test_team

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def scope():
    owner=verified_user(email="scope-owner@example.invalid",workspace_name="Scope")
    account=AccountMembership.objects.get(user=owner).account
    grant_test_team(account)
    admin=get_user_model().objects.create_user(
        username="scope-admin",email="scope-admin@example.invalid",first_name="Local",last_name="Admin",
    )
    member=AccountMembership.objects.create(account=account,user=admin,role="admin")
    def authorize(user):
        start_enrollment(user)
        UserMFA.objects.filter(user=user).update(confirmed_at=timezone.now())
        token,raw=ControlToken.issue(
            user=user,name="Fixture",expires_at=timezone.now()+timedelta(hours=1),mfa_verified=True,
        )
        client=APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
        return token,client
    owner_token,owner_client=authorize(owner)
    admin_token,admin_client=authorize(admin)
    invite=WorkspaceInvitation.objects.create(
        account=account,email="new-admin@example.invalid",role="admin",
        token_digest="a"*64,invited_by=owner,expires_at=timezone.now()+timedelta(days=1),
    )
    foreign=Account.objects.create(name="Foreign",slug="scope-foreign")
    other=WorkspaceInvitation.objects.create(
        account=foreign,email="foreign@example.invalid",role="viewer",
        token_digest="b"*64,invited_by=owner,expires_at=timezone.now()+timedelta(days=1),
    )
    return (account,owner,member,owner_token,owner_client,admin_token,admin_client,
            invite,foreign,other)


def url(scope,suffix):
    return f"/control/v2/workspaces/{scope[0].pk}/{suffix}"


def test_admin_cannot_revoke_admin_invitation_or_cross_workspace(scope):
    admin,owner,invite,foreign=scope[6],scope[4],scope[7],scope[9]
    response=admin.post(url(scope,f"invitations/{invite.pk}/revoke/"),{},format="json")
    assert response.status_code==403
    invite.refresh_from_db()
    assert invite.revoked_at is None
    response=owner.post(url(scope,f"invitations/{foreign.pk}/revoke/"),{},format="json")
    assert response.status_code==404
    foreign.refresh_from_db()
    assert foreign.revoked_at is None
    response=owner.post(url(scope,f"invitations/{invite.pk}/revoke/"),{},format="json")
    assert response.status_code==200
    invite.refresh_from_db()
    assert invite.revoked_at is not None


def test_late_committed_admin_downgrade_cannot_send_or_create_invitation(scope):
    member=scope[2]
    original=api_views._locked_admin
    faults=[]
    def change_before_lock(request,account_id):
        def downgrade():
            try:
                AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()
        thread=Thread(target=downgrade)
        thread.start()
        thread.join(5)
        assert not thread.is_alive() and not faults
        return original(request,account_id)
    with (
        patch.object(api_views,"_locked_admin",side_effect=change_before_lock),
        patch.object(api_views,"send_invitation") as send,
    ):
        response=scope[6].post(url(scope,"team/"),{"email":"invite@example.invalid","role":"viewer"},
                              format="json")
    assert response.status_code==403,response.data
    send.assert_not_called()
    assert not WorkspaceInvitation.objects.filter(email="invite@example.invalid").exists()
    assert AccountMembership.objects.get(pk=member.pk).role=="viewer"


def test_member_metadata_scope_and_late_token_revocation(scope):
    result=scope[4].get(url(scope,"team/"))
    assert result.status_code==200,result.data
    assert result["Cache-Control"]=="private, no-store"
    admin=[row for row in result.json()["members"] if row["id"]==str(scope[2].pk)][0]
    assert admin["name"]=="Local Admin" and admin["totp_enabled"] is True
    assert scope[8].pk!=scope[0].pk
    assert scope[4].get(f"/control/v2/workspaces/{scope[8].pk}/team/").status_code==404
    check=api_views.can_invite
    def revoke(account_id):
        ControlToken.objects.filter(pk=scope[3].pk).update(is_active=False,revoked_at=timezone.now())
        return check(account_id)
    with patch.object(api_views,"can_invite",side_effect=revoke):
        response=scope[4].get(url(scope,"team/"))
    assert response.status_code==401
    assert "members" not in response.json()
