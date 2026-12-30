"""Exact current-owner admission for notification channel rule mutations."""
from datetime import timedelta
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.alerts import api, fanout_settings
from apps.alerts.models import (
    FailureAlertPreference,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
)
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.webhooks.models import Account, Project


@pytest.fixture
def scope():
    user = get_user_model().objects.create_user(
        username="alert-race@example.test", email="alert-race@example.test",
    )
    account = Account.objects.create(name="Alert race", slug="alert-race")
    project = Project.objects.create(account=account, name="Race", slug="race")
    member = AccountMembership.objects.create(account=account, user=user, role="owner")
    UserMFA.objects.create(user=user, encrypted_secret="fixture-only", confirmed_at=timezone.now())
    token, raw = ControlToken.issue(
        user=user, name="Fixture", expires_at=timezone.now() + timedelta(minutes=5),
        mfa_verified=True,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    channel = ProjectAlertChannel.objects.create(
        project=project, owner=user, kind="email", enabled=True,
        failure_enabled=True, recovery_enabled=True,
    )
    ProjectAlertChannelMode.objects.create(project=project)
    return project, member, token, client, channel


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("payload", [{"failure": False, "recovery": False}, {"remove": True}])
def test_alert_rule_mutation_rejects_late_owner_demotion(scope, payload):
    project, member, _, client, channel = scope
    path = f"/control/v2/projects/{project.pk}/alerts/channels/email/"
    if connection.vendor != "postgresql":
        original = fanout_settings.lock_project_control_actor

        def demote(request, current, **kwargs):
            AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            return original(request, current, **kwargs)

        with patch.object(fanout_settings, "lock_project_control_actor", side_effect=demote):
            result = client.patch(path, payload, format="json")
        assert result.status_code == 403
    else:
        locked, release, ready = Event(), Event(), Event()
        faults, pids, outcomes = [], [], []

        def holder():
            try:
                with transaction.atomic():
                    Account.objects.select_for_update(no_key=True).get(pk=project.account_id)
                    locked.set()
                    if not release.wait(8):
                        raise AssertionError("fixture release deadline")
                    AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()

        def mutate():
            try:
                connection.ensure_connection()
                pids.append(connection.connection.info.backend_pid)
                ready.set()
                outcomes.append(client.patch(path, payload, format="json"))
            except Exception as exc:
                faults.append(type(exc).__name__)
            finally:
                close_old_connections()

        hold, attempt = Thread(target=holder), Thread(target=mutate)
        hold.start()
        try:
            assert locked.wait(5)
            attempt.start()
            assert ready.wait(5)
            deadline = monotonic() + 5
            waiting = False
            while monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=%s",
                        [pids[0]],
                    )
                    waiting = cursor.fetchone() == (True,)
                if waiting:
                    break
                sleep(0.025)
            assert waiting, "actual PostgreSQL workspace lock wait was not observed"
        finally:
            release.set()
            hold.join(8)
            if attempt.ident is not None:
                attempt.join(8)
        assert not hold.is_alive() and not attempt.is_alive() and not faults
        assert len(outcomes) == 1 and outcomes[0].status_code == 403
        assert AccountMembership.objects.get(pk=member.pk).role == "viewer"
    channel.refresh_from_db()
    assert channel.enabled and channel.failure_enabled and channel.recovery_enabled


@pytest.mark.django_db(transaction=True)
def test_alert_nullable_rules_preserve_historical_writer(scope):
    project, _, _, _, channel = scope
    executor = MigrationExecutor(connection)
    old = executor.loader.project_state([("alerts", "0017_join_recovery_and_main_histories")])
    model = old.apps.get_model("alerts", "ProjectAlertChannel")
    assert not {"failure_enabled", "recovery_enabled"} & {
        field.name for field in model._meta.fields
    }
    historical = model.objects.create(
        project_id=project.pk, owner_id=channel.owner_id, kind="slack", enabled=True,
    )
    row = ProjectAlertChannel.objects.get(pk=historical.pk)
    assert row.failure_enabled is None and row.recovery_enabled is None and row.enabled
    assert executor.loader.graph.leaf_nodes("alerts") == [
        ("alerts", "0018_join_channel_rules_and_main_histories")
    ]
    assert {("alerts", "0017_channel_notification_rules"),
            ("alerts", "0017_join_recovery_and_main_histories")} <= set(
        executor.loader.applied_migrations
    )


@pytest.mark.django_db(transaction=True)
@override_settings(RESEND_API_KEY="fixture-only", AUTH_EMAIL_FROM="fixture@example.test")
def test_alert_test_rejects_late_original_token_revocation(scope):
    project, _, token, client, channel = scope
    FailureAlertPreference.objects.create(project=project, owner=channel.owner, enabled=True)
    path = f"/control/v2/projects/{project.pk}/alerts/test/"

    def revoke():
        ControlToken.objects.filter(pk=token.pk).update(is_active=False, revoked_at=timezone.now())

    with patch("apps.alerts.api.send_test_failure_alert.delay") as enqueue:
        if connection.vendor != "postgresql":
            original = api.lock_project_control_actor

            def stale(request, current, **kwargs):
                revoke()
                return original(request, current, **kwargs)

            with patch.object(api, "lock_project_control_actor", side_effect=stale):
                result = client.post(path, {}, format="json")
            assert result.status_code == 401
        else:
            locked, release, ready = Event(), Event(), Event()
            faults, pids, outcomes = [], [], []

            def holder():
                try:
                    with transaction.atomic():
                        Account.objects.select_for_update(no_key=True).get(pk=project.account_id)
                        locked.set()
                        if not release.wait(8):
                            raise AssertionError("fixture release deadline")
                        revoke()
                except Exception as exc:
                    faults.append(type(exc).__name__)
                finally:
                    close_old_connections()

            def mutate():
                try:
                    connection.ensure_connection()
                    pids.append(connection.connection.info.backend_pid)
                    ready.set()
                    outcomes.append(client.post(path, {}, format="json"))
                except Exception as exc:
                    faults.append(type(exc).__name__)
                finally:
                    close_old_connections()

            hold, attempt = Thread(target=holder), Thread(target=mutate)
            hold.start()
            try:
                assert locked.wait(5)
                attempt.start()
                assert ready.wait(5)
                deadline = monotonic() + 5
                waiting = False
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=%s",
                            [pids[0]],
                        )
                        waiting = cursor.fetchone() == (True,)
                    if waiting:
                        break
                    sleep(0.025)
                assert waiting, "actual PostgreSQL workspace lock wait was not observed"
            finally:
                release.set()
                hold.join(8)
                if attempt.ident is not None:
                    attempt.join(8)
            assert not hold.is_alive() and not attempt.is_alive() and not faults
            assert len(outcomes) == 1 and outcomes[0].status_code == 401
            assert not ControlToken.objects.get(pk=token.pk).is_active
        enqueue.assert_not_called()
    assert not FailureAlertRateWindow.objects.filter(project=project).exists()
