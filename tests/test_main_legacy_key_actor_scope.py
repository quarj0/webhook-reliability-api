"""Actual legacy key lifecycle and current project actor scope; no scoped issuance."""
from datetime import timedelta
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.api_keys import api_views
from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, APIKey, Project

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def scope():
    cache.clear()
    account=Account.objects.create(name="Keys",slug="key-actor-main")
    project=Project.objects.create(account=account,name="Own",slug="own")
    other=Project.objects.create(
        account=Account.objects.create(name="Foreign",slug="key-actor-foreign"),
        name="Other",slug="other",
    )
    user=get_user_model().objects.create_user(username="key-actor")
    member=AccountMembership.objects.create(account=account,user=user,role="developer")
    token,raw=ControlToken.issue(
        user=user,name="Fixture",expires_at=timezone.now()+timedelta(minutes=10),
    )
    client=APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
    existing,_=APIKey.issue(project=project,name="Existing",expires_at=None)
    foreign,_=APIKey.issue(project=other,name="Foreign",expires_at=None)
    return project,other,member,token,client,existing,foreign


def path(scope,suffix=""):
    return f"/control/v2/projects/{scope[0].pk}/api-keys/{suffix}"


def test_legacy_key_create_edit_rotate_revoke_preserves_exact_scope(scope):
    client=scope[4]
    response=client.post(path(scope),{"name":"legacy"},format="json")
    assert response.status_code==201,response.data
    key=APIKey.objects.get(pk=response.json()["api_key"]["id"])
    assert key.scopes is None and key.matches(response.json()["key"])
    assert response["Cache-Control"]=="private, no-store"
    response=client.patch(path(scope,f"{key.pk}/"),{"name":"Edited"},format="json")
    assert response.status_code==200,response.data
    key.refresh_from_db()
    assert key.name=="Edited" and key.scopes is None
    response=client.post(path(scope,f"{key.pk}/rotate/"),{},format="json")
    assert response.status_code==201,response.data
    replacement=APIKey.objects.get(pk=response.json()["api_key"]["id"])
    key.refresh_from_db()
    assert not key.is_usable() and replacement.scopes is None
    response=client.delete(path(scope,f"{replacement.pk}/"))
    assert response.status_code==204
    replacement.refresh_from_db()
    assert not replacement.is_usable()
    assert client.post(path(scope,f"{scope[6].pk}/delete/"),{},format="json").status_code==404
    assert APIKey.objects.filter(pk=scope[6].pk).exists()


def test_explicit_scope_issuance_and_foreign_project_remain_refused(scope):
    client=scope[4]
    result=client.get(path(scope,"scopes/"))
    assert result.status_code==200,result.data
    assert result.json()["scoped_issuance_available"] is False
    assert all(row["available"] is False for row in result.json()["scopes"])
    before=APIKey.objects.count()
    refusal=client.post(path(scope),{"name":"not legacy","scopes":["sources:read"]},format="json")
    assert refusal.status_code==400
    assert APIKey.objects.count()==before and "key" not in refusal.json()
    assert client.get(f"/control/v2/projects/{scope[1].pk}/api-keys/").status_code==404


def test_current_member_downgrade_after_initial_scope_refuses_key_mutation(scope):
    client,member,key=scope[4],scope[2],scope[5]
    original=api_views.lock_project_control_actor
    faults=[]
    def downgrade(request,project):
        def mutate():
            try:
                AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()
        thread=Thread(target=mutate)
        thread.start()
        thread.join(5)
        assert not thread.is_alive() and not faults
        return original(request,project)
    with patch.object(api_views,"lock_project_control_actor",side_effect=downgrade):
        response=client.post(path(scope,f"{key.pk}/rotate/"),{},format="json")
    assert response.status_code==403,response.data
    key.refresh_from_db()
    assert key.is_usable() and APIKey.objects.filter(project=scope[0]).count()==1


def test_key_creation_throttle_is_user_scoped_and_not_read_throttle(scope):
    client=scope[4]
    for _ in range(30):
        assert client.post(path(scope),{},format="json").status_code==400
    assert client.post(path(scope),{},format="json").status_code==429
    assert client.get(path(scope)).status_code==200
    sibling=get_user_model().objects.create_user(username="unthrottled-sibling")
    AccountMembership.objects.create(account=scope[0].account,user=sibling,role="developer")
    _,raw=ControlToken.issue(
        user=sibling,name="Fixture",expires_at=timezone.now()+timedelta(minutes=5),
    )
    other=APIClient()
    other.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
    assert other.post(path(scope),{},format="json").status_code==400
    assert APIKey.objects.filter(project=scope[0]).count()==1


def test_late_original_token_expiry_refuses_key_creation_without_legacy_fallback(scope):
    original=api_views.reauthenticate_control_actor
    def expire(request):
        ControlToken.objects.filter(pk=scope[3].pk).update(
            expires_at=timezone.now()-timedelta(seconds=1),
        )
        return original(request)
    with patch.object(api_views,"reauthenticate_control_actor",side_effect=expire):
        result=scope[4].post(path(scope),{"name":"must-not-issue"},format="json")
    assert result.status_code==401
    assert "key" not in result.json()
    assert APIKey.objects.filter(project=scope[0]).count()==1


def test_rotation_rejects_member_removed_during_actual_workspace_lock_wait(scope):
    project,member,key=scope[0],scope[2],scope[5]
    if connection.vendor!="postgresql":
        original=api_views.lock_project_control_actor
        def deactivate(request,project):
            AccountMembership.objects.filter(pk=member.pk).update(is_active=False)
            return original(request,project)
        with patch.object(api_views,"lock_project_control_actor",side_effect=deactivate):
            result=scope[4].post(path(scope,f"{key.pk}/rotate/"),{},format="json")
        assert result.status_code in (403,404),result.data
    else:
        locked,release,ready=Event(),Event(),Event()
        faults,pids,outcomes=[],[],[]
        def holder():
            try:
                with transaction.atomic():
                    Account.objects.select_for_update(no_key=True).get(pk=project.account_id)
                    locked.set()
                    if not release.wait(8):
                        raise AssertionError("fixture release deadline")
                    AccountMembership.objects.filter(pk=member.pk).update(is_active=False)
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()
        def rotate():
            try:
                connection.ensure_connection()
                pids.append(connection.connection.info.backend_pid)
                ready.set()
                outcomes.append(scope[4].post(path(scope,f"{key.pk}/rotate/"),{},format="json"))
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()
        hold,attempt=Thread(target=holder),Thread(target=rotate)
        hold.start()
        try:
            assert locked.wait(5)
            attempt.start()
            assert ready.wait(5)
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
            assert waiting,"actual PostgreSQL workspace lock wait was not observed"
        finally:
            release.set()
            hold.join(8)
            if attempt.ident is not None:
                attempt.join(8)
        assert not hold.is_alive() and not attempt.is_alive() and not faults
        assert len(outcomes)==1 and outcomes[0].status_code in (403,404),outcomes
        assert not AccountMembership.objects.get(pk=member.pk).is_active
    key.refresh_from_db()
    assert key.is_usable() and APIKey.objects.filter(project=project).count()==1
