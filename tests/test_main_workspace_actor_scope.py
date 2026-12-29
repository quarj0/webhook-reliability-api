"""Actual current workspace actor scope for existing invitation/member mutations."""
from datetime import timedelta
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceInvitation
from apps.security import passwordless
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


def _accept_fixture(scope, mode):
    user=get_user_model().objects.create_user(
        username=f"invite-{mode}",email=f"invite-{mode}@example.invalid",
    )
    raw_invite="fixture-invite-token-"+mode
    invitation=WorkspaceInvitation.objects.create(
        account=scope[0],email=user.email,role="developer",
        token_digest=passwordless.digest(raw_invite),invited_by=scope[1],
        expires_at=timezone.now()+timedelta(days=1),
    )
    token,raw=ControlToken.issue(
        user=user,name="Fixture invite",expires_at=timezone.now()+timedelta(minutes=10),
    )
    return user,invitation,token,raw,raw_invite


def _accept_while_authority_changes(scope, mode):
    user,invitation,token,raw,raw_invite=_accept_fixture(scope,mode)
    session_change=mode in {"revoked","expired"}

    def mutate():
        if mode=="revoked":
            ControlToken.objects.filter(pk=token.pk).update(
                is_active=False,revoked_at=timezone.now(),
            )
        elif mode=="expired":
            ControlToken.objects.filter(pk=token.pk).update(
                expires_at=timezone.now()-timedelta(seconds=1),
            )
        elif mode=="inactive":
            get_user_model().objects.filter(pk=user.pk).update(is_active=False)
        else:
            get_user_model().objects.filter(pk=user.pk).update(email="changed@example.invalid")

    def request():
        client=APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
        return client.post("/control/v2/workspaces/invitations/accept/",
                           {"token":raw_invite},format="json")

    if connection.vendor!="postgresql":
        # The broad SQLite suite cannot exercise row lock waits. Keep the same
        # late-authority semantic checks; the mandatory native job requires PG.
        original=passwordless.lock_workspace if session_change else api_views.accept_invitation

        def changed(*args,**kwargs):
            mutate()
            return original(*args,**kwargs)

        target=passwordless if session_change else api_views
        name="lock_workspace" if session_change else "accept_invitation"
        with patch.object(target,name,side_effect=changed):
            result=request()
        assert result.status_code in (400,401),result.data
    else:
        locked=Event()
        release=Event()
        request_ready=Event()
        failures=[]
        outcomes=[]
        pids=[]

        def holder():
            try:
                with transaction.atomic():
                    if session_change:
                        Account.objects.select_for_update(no_key=True).get(pk=scope[0].pk)
                    else:
                        get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)
                    locked.set()
                    if not release.wait(8):
                        raise AssertionError("fixture release deadline")
                    if not session_change:
                        mutate()
            except Exception as exc:
                failures.append(type(exc).__name__)
            finally:
                close_old_connections()

        def attempt():
            try:
                connection.ensure_connection()
                pids.append(connection.connection.info.backend_pid)
                request_ready.set()
                outcomes.append(request())
            except Exception as exc:
                failures.append(type(exc).__name__)
            finally:
                close_old_connections()

        hold=Thread(target=holder)
        racing=Thread(target=attempt)
        hold.start()
        try:
            assert locked.wait(5)
            racing.start()
            assert request_ready.wait(5)
            deadline=monotonic()+5
            waiting=False
            while monotonic()<deadline:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=%s",
                        [pids[0]],
                    )
                    waiting=cursor.fetchone()==(True,)
                if waiting:
                    break
                sleep(0.025)
            assert waiting,"actual PostgreSQL row lock wait was not observed"
            if session_change:
                mutate()
        finally:
            release.set()
            hold.join(8)
            if racing.ident is not None:
                racing.join(8)
        assert not hold.is_alive() and not racing.is_alive() and not failures
        assert len(outcomes)==1 and outcomes[0].status_code in (400,401),outcomes
    invitation.refresh_from_db()
    assert invitation.accepted_at is None
    assert not AccountMembership.objects.filter(account=scope[0],user=user).exists()


def test_invitation_accept_rechecks_original_session_after_workspace_lock(scope):
    for mode in ("revoked","expired"):
        _accept_while_authority_changes(scope,mode)


def test_invitation_accept_rechecks_current_active_email_after_user_lock(scope):
    for mode in ("inactive","changed-email"):
        _accept_while_authority_changes(scope,mode)
