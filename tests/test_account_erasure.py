import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.base import User
from apps.controlplane.models import (
    AccountErasure,
    AccountMembership,
    BillingRecord,
    ControlToken,
    ProjectSubscription,
    RetainedFinancialRecord,
)
from apps.ingress.models import IncomingSource
from apps.webhooks.models import Account, Endpoint, Event, Project

START = "/control/v2/account/deletion/"


@pytest.fixture
def customer(db, settings):
    settings.ACCOUNT_ERASURE_ENABLED = True
    settings.ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS = 365
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = "a2tra2tra2tra2tra2tra2tra2tra2tra2tra2tra2s="
    user = User.objects.create_user(username="erase@example.test", email="erase@example.test")
    account = Account.objects.create(name="Personal", slug="personal")
    AccountMembership.objects.create(user=user, account=account, role="owner")
    project = Project.objects.create(name="Project", slug="project", account=account)
    # Django rolls back user rows between tests, but DRF's throttle cache
    # survives and may reuse the same user ID. Keep each fixture isolated
    # without changing production throttling or clearing unrelated keys.
    from rest_framework.throttling import ScopedRateThrottle

    throttle = ScopedRateThrottle()
    cache_key = throttle.cache_format % {"scope": "account_erasure", "ident": user.pk}
    throttle.cache.delete(cache_key)
    try:
        yield user, account, project
    finally:
        throttle.cache.delete(cache_key)


def session(user):
    token, _ = ControlToken.issue(
        user=user,
        name="Dashboard session",
        expires_at=timezone.now() + timedelta(hours=1),
        mfa_verified=True,
    )
    client = APIClient()
    client.force_authenticate(user=user, token=token)
    return client, token



@patch("apps.security.account_erasure_api.journal_scope")
def test_typed_account_deletion_and_purge_isolate_account_and_retain_minimum(journal, customer):
    user, account, project = customer
    endpoint = Endpoint.objects.create(project=project, name="Test", url="https://example.test")
    event = Event.objects.create(endpoint=endpoint, event_type="test.event", payload={})
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="team", provider="direct"
    )
    payment = BillingRecord.objects.create(
        subscription=subscription,
        provider="direct",
        external_id="example-charge",
        amount_minor=2500,
        currency="GHS",
        status="succeeded",
        occurred_at=timezone.now(),
    )
    other = User.objects.create_user(username="other@example.test", email="other@example.test")
    shared = Account.objects.create(name="Shared", slug="shared")
    AccountMembership.objects.create(user=other, account=shared, role="owner")
    AccountMembership.objects.create(user=user, account=shared, role="developer")
    client, _ = session(user)
    response = client.get(START)
    assert response.data["workspaces"] == ["Personal"]
    another, _ = session(user)
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 202
    assert another.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 403
    account.refresh_from_db()
    user.refresh_from_db()
    assert not account.is_active and not user.is_active
    project.refresh_from_db()
    assert not project.is_active
    job = AccountErasure.objects.get(user=user)
    assert job.token_digest == ""
    journal.assert_called_once()
    with patch(
        "apps.controlplane.management.commands.process_account_erasure.go_project_erasure"
    ) as go:
        call_command("process_account_erasure")
        go.assert_called_once_with([str(project.pk)], workspaces=[str(account.pk)], purge=False)
        AccountErasure.objects.filter(pk=job.pk).update(purge_after=timezone.now())
        call_command("process_account_erasure")
        go.assert_called_with([str(project.pk)], workspaces=[str(account.pk)], purge=True)
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Account.objects.filter(pk=account.pk).exists()
    assert not Project.objects.filter(pk=project.pk).exists()
    assert not Event.objects.filter(pk=event.pk).exists()
    assert Account.objects.filter(pk=shared.pk, is_active=True).exists()
    assert not BillingRecord.objects.filter(pk=payment.pk).exists()
    retained = RetainedFinancialRecord.objects.get(payment_id=payment.pk)
    assert retained.details["amount_minor"] == 2500
    assert user.email not in str(retained.details)
def test_confirmation_and_purge_isolate_account_and_retain_minimum(journal, customer):
    user, account, project = customer
    endpoint = Endpoint.objects.create(project=project, name="Test", url="https://example.test")
    event = Event.objects.create(endpoint=endpoint, event_type="test.event", payload={})
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="team", provider="direct"
    )
    payment = BillingRecord.objects.create(
        subscription=subscription,
        provider="direct",
        external_id="example-charge",
        amount_minor=2500,
        currency="GHS",
        status="succeeded",
        occurred_at=timezone.now(),
    )
    other = User.objects.create_user(username="other@example.test", email="other@example.test")
    shared = Account.objects.create(name="Shared", slug="shared")
    AccountMembership.objects.create(user=other, account=shared, role="owner")
    AccountMembership.objects.create(user=user, account=shared, role="developer")
    client, _ = session(user)
    response = client.get(START)
    assert response.data["workspaces"] == ["Personal"]
    token = request_link(client)
    another, _ = session(user)
    assert (
        another.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code
        == 403
    )
    assert (
        client.post(CONFIRM, {"browser": "8" * 64, "token": token}, format="json").status_code
        == 403
    )
    assert client.get(CONFIRM).status_code == 405
    payload = {"browser": BROWSER, "token": token}
    assert client.post(CONFIRM, payload, format="json").status_code == 202
    assert client.post(CONFIRM, payload, format="json").status_code == 403
    account.refresh_from_db()
    user.refresh_from_db()
    assert not account.is_active and not user.is_active
    project.refresh_from_db()
    assert not project.is_active
    job = AccountErasure.objects.get(user=user)
    assert job.token_digest == ""
    with (
        patch(
            "apps.controlplane.management.commands.process_account_erasure.go_project_erasure"
        ) as go,
    ):
        call_command("process_account_erasure")
        journal.assert_called_once()
        go.assert_called_once_with([str(project.pk)], workspaces=[str(account.pk)], purge=False)
        AccountErasure.objects.filter(pk=job.pk).update(purge_after=timezone.now())
        call_command("process_account_erasure")
        go.assert_called_with([str(project.pk)], workspaces=[str(account.pk)], purge=True)
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Account.objects.filter(pk=account.pk).exists()
    assert not Project.objects.filter(pk=project.pk).exists()
    assert not Event.objects.filter(pk=event.pk).exists()
    assert Account.objects.filter(pk=shared.pk, is_active=True).exists()
    assert not BillingRecord.objects.filter(pk=payment.pk).exists()
    retained = RetainedFinancialRecord.objects.get(payment_id=payment.pk)
    assert retained.details["amount_minor"] == 2500
    assert user.email not in str(retained.details)




def test_unsettled_go_allocation_blocks_erasure_before_freeze(customer):
    user, account, project = customer
    now = timezone.now()
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="flex", provider="direct",
    )
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=account, subscription=subscription, source=WorkspaceGoAllocation.Source.FLEX,
        epoch=1, units=10, month=now.date().replace(day=1), expires_at=now + timedelta(hours=1),
        project_ids=[str(project.pk)],
    )
    client, _ = session(user)
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 400
    assert not AccountErasure.objects.filter(user=user).exists()
    allocation.consumed = 0
    allocation.save(update_fields=["consumed"])
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 202
def test_typed_account_deletion_requires_exact_email_and_revokes_sessions(journal, customer):
    user, account, _ = customer
    client, first = session(user)
    _, second = session(user)
    for value in ("wrong@example.test", user.email.upper(), user.email + " "):
        response = client.delete(START, {"confirmation_email": value}, format="json")
        assert response.status_code == 400
    assert client.post(START, {}, format="json").status_code == 405
    assert not AccountErasure.objects.filter(user=user).exists()
    response = client.delete(START, {"confirmation_email": user.email}, format="json")
    assert response.status_code == 202
    journal.assert_called_once()
    for obj in (user, account, first, second):
        obj.refresh_from_db()
        assert not obj.is_active
    assert AccountErasure.objects.get(user=user).confirmed_at is not None
def test_typed_account_deletion_requires_exact_email_and_revokes_sessions(journal, customer):
    user, account, _ = customer
    client, first = session(user)
    _, second = session(user)
    url = "/control/v2/account/deletion/"
    for value in ("wrong@example.test", user.email.upper(), user.email + " "):
        response = client.delete(url, {"confirmation_email": value}, format="json")
        assert response.status_code == 400
    assert not AccountErasure.objects.filter(user=user).exists()
    with patch("apps.security.account_erasure_api._mail") as sender:
        response = client.delete(url, {"confirmation_email": user.email}, format="json")
        assert response.status_code == 202
        sender.assert_not_called()
    journal.assert_called_once()
    for obj in (user, account, first, second):
        obj.refresh_from_db()
        assert not obj.is_active
    assert AccountErasure.objects.get(user=user).confirmed_at is not None


def test_typed_account_deletion_rejects_stale_session(customer):
    user, _, _ = customer
    client, token = session(user)
    token.created_at = timezone.now() - timedelta(minutes=30)
    token.save(update_fields=["created_at"])
    response = client.delete(
        "/control/v2/account/deletion/", {"confirmation_email": user.email}, format="json",
    )
    assert response.status_code == 403
    assert not AccountErasure.objects.filter(user=user).exists()


def test_typed_account_deletion_rolls_back_on_journal_failure(customer):
    user, account, _ = customer
    client, token = session(user)
    with patch(
        "apps.security.account_erasure_api.journal_scope",
        side_effect=psycopg.OperationalError("fixture unavailable"),
    ):
        response = client.delete(
            "/control/v2/account/deletion/", {"confirmation_email": user.email}, format="json",
        )
    assert response.status_code == 503
    for obj in (user, account, token):
        obj.refresh_from_db()
        assert obj.is_active
    assert not AccountErasure.objects.filter(user=user).exists()


def test_unsettled_go_allocation_blocks_erasure_before_freeze(customer):
    user, account, project = customer
    now = timezone.now()
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="flex", provider="direct",
    )
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=account, subscription=subscription, source=WorkspaceGoAllocation.Source.FLEX,
        epoch=1, units=10, month=now.date().replace(day=1), expires_at=now + timedelta(hours=1),
        project_ids=[str(project.pk)],
    )
    client, _ = session(user)
    with patch("apps.security.account_erasure_api._mail") as sender:
        assert client.post(START, {"browser": BROWSER}, format="json").status_code == 400
        sender.assert_not_called()
    assert not AccountErasure.objects.filter(user=user).exists()
    allocation.consumed = 0
    allocation.save(update_fields=["consumed"])
    assert request_link(client)




def test_last_owner_must_transfer_shared_workspace(customer):
    user, account, _ = customer
    other = User.objects.create_user(username="member@example.test", email="member@example.test")
    AccountMembership.objects.create(user=other, account=account, role="viewer")
    client, _ = session(user)
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 400
    assert not AccountErasure.objects.filter(user=user).exists()
def test_bound_go_grant_is_settled_automatically(journal, customer):
    user, account, project = customer
    now = timezone.now()
    WorkspaceGoAllocation.objects.create(
        workspace=account, source=WorkspaceGoAllocation.Source.FREE,
        epoch=1, units=10, month=now.date().replace(day=1), expires_at=now + timedelta(hours=1),
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    client, _ = session(user)
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 202
    project.refresh_from_db()
    account.refresh_from_db()
    assert not project.is_active and not account.is_active
    journal.assert_called_once()
def test_bound_go_grant_is_settled_automatically(journal, customer):
    user, account, project = customer
    now = timezone.now()
    allocation = WorkspaceGoAllocation.objects.create(
        workspace=account, source=WorkspaceGoAllocation.Source.FREE,
        epoch=1, units=10, month=now.date().replace(day=1), expires_at=now + timedelta(hours=1),
        project_ids=[str(project.pk)], target_id=uuid4(),
    )
    client, _ = session(user)
    token = request_link(client)
    assert (
        client.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code == 202
    )
    project.refresh_from_db()
    account.refresh_from_db()
    assert not project.is_active and not account.is_active

    def settle(target, *, workspace_id, allocation_id):
        assert workspace_id == account.pk and allocation_id == allocation.pk
        WorkspaceGoAllocation.objects.filter(pk=allocation_id).update(consumed=0)

    command = "apps.controlplane.management.commands.process_account_erasure"
    with (
        patch(f"{command}.go_project_erasure") as erase,
        patch(f"{command}.psycopg.connect"),
        patch(f"{command}.seal_and_reconcile", side_effect=settle) as reconcile,
    ):
        call_command("process_account_erasure")
        reconcile.assert_called_once()
        allocation.refresh_from_db()
        assert allocation.consumed == 0
        assert AccountErasure.objects.get(user=user).purge_after is not None
        AccountErasure.objects.filter(user=user).update(purge_after=timezone.now())
        call_command("process_account_erasure")
        reconcile.assert_called_once()
        erase.assert_called_with([str(project.pk)], workspaces=[str(account.pk)], purge=True)
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Account.objects.filter(pk=account.pk).exists()
    assert not Project.objects.filter(pk=project.pk).exists()
    journal.assert_called_once()


def test_erasure_status_is_read_only(customer):
    import json
    from io import StringIO

    user, account, project = customer
    output = StringIO()
    call_command("process_account_erasure", "--status", stdout=output)
    status = json.loads(output.getvalue())
    assert status["enabled"] is True
    assert status["confirmed_pending"] == 0
    assert status["workspaces_active"] >= 1
    assert status["projects_active"] >= 1
    assert User.objects.filter(pk=user.pk, is_active=True).exists()
    assert Account.objects.filter(pk=account.pk, is_active=True).exists()
    assert Project.objects.filter(pk=project.pk, is_active=True).exists()


def test_unverified_payment_blocks_erasure(customer):
    user, account, project = customer
    from apps.controlplane.account_erasure import unsettled_billing

    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="flex", provider="direct",
    )
    record = BillingRecord.objects.create(
        subscription=subscription, provider="direct",
        external_id="whr_unverified_erasure", plan_code="flex",
        amount_minor=3000, currency="GHS",
        status=BillingRecord.Status.UNVERIFIED, occurred_at=timezone.now(),
    )
    assert unsettled_billing([account.pk])
    client, _ = session(user)
    with patch("apps.security.account_erasure_api._mail") as sender:
        assert client.post(START, {"browser": BROWSER}, format="json").status_code == 400
        sender.assert_not_called()
    assert not AccountErasure.objects.filter(user=user).exists()
    record.status = BillingRecord.Status.FAILED
    record.save(update_fields=["status"])
    # An old local failure is still ambiguous without provider evidence.
    assert unsettled_billing([account.pk])
    record.provider_status = "failed"
    record.save(update_fields=["provider_status"])
    assert not unsettled_billing([account.pk])


def test_last_owner_must_transfer_shared_workspace(customer):
    user, account, _ = customer
    other = User.objects.create_user(username="member@example.test", email="member@example.test")
    AccountMembership.objects.create(user=other, account=account, role="viewer")
    client, _ = session(user)
    with patch("apps.security.account_erasure_api._mail") as sender:
        assert client.post(START, {"browser": BROWSER}, format="json").status_code == 400
        sender.assert_not_called()
    assert not AccountErasure.objects.filter(user=user).exists()




def test_unavailable_journal_rolls_back_typed_erasure_and_allows_retry(customer):
    user, account, _ = customer
    client, session_token = session(user)
    with patch(
        "apps.security.account_erasure_api.journal_scope",
        side_effect=psycopg.OperationalError("fixture journal unavailable"),
    ):
        assert client.delete(
            START, {"confirmation_email": user.email}, format="json"
        ).status_code == 503
    user.refresh_from_db()
    account.refresh_from_db()
    session_token.refresh_from_db()
    assert user.is_active and account.is_active and session_token.is_active
    assert not AccountErasure.objects.filter(user=user).exists()
    with patch("apps.security.account_erasure_api.journal_scope") as journal:
        assert client.delete(
            START, {"confirmation_email": user.email}, format="json"
        ).status_code == 202
        journal.assert_called_once()
    user.refresh_from_db()
    assert not user.is_active
def test_typed_account_deletion_and_ingress_purge(journal, customer):
    user, _, project = customer
    source = IncomingSource.objects.create(
        project=project,
        provider="custom",
        name="Test",
        signing_secret="example-test-secret",
    )
    client, _ = session(user)
    assert client.delete(
        START, {"confirmation_email": user.email}, format="json"
    ).status_code == 202
    AccountErasure.objects.filter(user=user).update(purge_after=timezone.now())
    with patch("apps.controlplane.management.commands.process_account_erasure.go_project_erasure"):
        call_command("process_account_erasure")
    journal.assert_called_once()
    assert not IncomingSource.objects.filter(pk=source.pk).exists()
def test_expired_token_and_ingress_purge(journal, customer):
    user, _, project = customer
    client, _ = session(user)
    token = request_link(client)
    AccountErasure.objects.filter(user=user).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert (
        client.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code == 403
    )
    token = request_link(client)
    source = IncomingSource.objects.create(
        project=project,
        provider="custom",
        name="Test",
        signing_secret="example-test-secret",
    )
    assert (
        client.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code == 202
    )
    AccountErasure.objects.filter(user=user).update(purge_after=timezone.now())
    with patch("apps.controlplane.management.commands.process_account_erasure.go_project_erasure"):
        call_command("process_account_erasure")
    journal.assert_called_once()
    assert not IncomingSource.objects.filter(pk=source.pk).exists()


def test_external_journal_go_purge_and_restore_guard(customer, settings):
    from pathlib import Path
    from urllib.parse import urlsplit

    from apps.controlplane.account_erasure_stores import journal_entries, journal_scope

    dsn = os.getenv("HOOKSTRIDE_ERASURE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set a disposable PostgreSQL erasure fixture DSN.")
    parsed = urlsplit(dsn)
    assert parsed.hostname == "127.0.0.1" and parsed.path == "/hookstride_erasure_test"
    settings.ACCOUNT_ERASURE_JOURNAL_DSN = dsn
    settings.ACCOUNT_ERASURE_GO_DATABASE_URL = dsn
    settings.ACCOUNT_ERASURE_JOURNAL_KEY = "fixture-journal-key" * 3
    journal_id = uuid4()
    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(journal_id)
    user, account, project = customer
    user_id, account_id, project_id = user.pk, account.pk, project.pk
    other_workspace, other_project = uuid4(), uuid4()
    allocation, other_allocation = uuid4(), uuid4()
    with psycopg.connect(dsn) as go:
        go.execute("CREATE TABLE hookstride_erasure_journal_identity (id uuid PRIMARY KEY)")
        go.execute("INSERT INTO hookstride_erasure_journal_identity VALUES (%s)", (journal_id,))
        for filename in ["schema.sql", "delivery_schema.sql", "workspace_budget.sql"]:
            go.execute((Path("dataplane") / filename).read_text())
        for workspace, go_project_id, grant in (
            (account_id, project_id, allocation),
            (other_workspace, other_project, other_allocation),
        ):
            go.execute("INSERT INTO hookstride_data.projects(id) VALUES (%s)", (go_project_id,))
            go.execute(
                """INSERT INTO hookstride_data.workspace_intake_projects (project_id, workspace_id)
                   VALUES (%s, %s)""", (go_project_id, workspace),
            )
            go.execute(
                """INSERT INTO hookstride_data.workspace_intake_grants
                   (workspace_id, month, allocated, expires_at, allocation_id, allocation_epoch)
                   VALUES (%s, date_trunc('month', now())::date, 1, now(), %s, 1)""",
                (workspace, grant),
            )
            go.execute(
                """INSERT INTO hookstride_data.workspace_intake_grant_projects
                   (allocation_id, project_id) VALUES (%s, %s)""", (grant, go_project_id),
            )
        authority = go.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]
    now = timezone.now()
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="flex", provider="direct",
    )
    WorkspaceGoAllocation.objects.create(
        id=allocation, workspace=account, subscription=subscription, epoch=1, units=1,
        source=WorkspaceGoAllocation.Source.FLEX, consumed=0, month=now.date().replace(day=1),
        target_id=authority, project_ids=[str(project_id)], expires_at=now,
    )
    call_command("process_account_erasure", "--init-journal")
    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(uuid4())
    with pytest.raises(psycopg.OperationalError, match="identity mismatch"):
        list(journal_entries())
    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(journal_id)
    client, _ = session(user)
    token = request_link(client)
    assert (
        client.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code == 202
    )
    job = AccountErasure.objects.get(user_id=user_id)
    extra_account, extra_project = uuid4(), uuid4()
    # Record newly confirmed scope when the original response did not finish.
    job.workspace_ids = [str(extra_account)]
    job.project_ids = [str(extra_project)]
    journal_scope(job)
    call_command("process_account_erasure")
    with psycopg.connect(dsn) as go:
        assert go.execute(
            "SELECT active FROM hookstride_data.projects WHERE id = %s",
            (project_id,),
        ).fetchone() == (False,)
    AccountErasure.objects.filter(user=user).update(purge_after=timezone.now())
    with pytest.raises(CommandError, match="need attention"):
        call_command("process_account_erasure")
    assert User.objects.filter(pk=user_id).exists()
    with psycopg.connect(dsn) as go:
        assert go.execute(
            "SELECT sealed_at FROM hookstride_data.workspace_intake_grants "
            "WHERE allocation_id = %s",
            (allocation,),
        ).fetchone() == (None,)
        go.execute(
            "UPDATE hookstride_data.workspace_intake_grants SET sealed_at = now() "
            "WHERE allocation_id = %s", (allocation,),
        )
        go.execute(
            "UPDATE hookstride_data.workspace_intake_projects SET workspace_id = %s "
            "WHERE project_id = %s", (account_id, other_project),
        )
    with pytest.raises(CommandError, match="need attention"):
        call_command("process_account_erasure")
    assert User.objects.filter(pk=user_id).exists()
    with psycopg.connect(dsn) as go:
        go.execute(
            "UPDATE hookstride_data.workspace_intake_projects SET workspace_id = %s "
            "WHERE project_id = %s", (other_workspace, other_project),
        )
        go.execute(
            "UPDATE hookstride_data.workspace_escrow_authority SET id = %s", (uuid4(),),
        )
    with pytest.raises(CommandError, match="need attention"):
        call_command("process_account_erasure")
    assert User.objects.filter(pk=user_id).exists()
    with psycopg.connect(dsn) as go:
        go.execute(
            "UPDATE hookstride_data.workspace_escrow_authority SET id = %s", (authority,),
        )
    call_command("process_account_erasure")
    [entry] = list(journal_entries())
    assert entry[0] == user_id
    assert set(entry[2]) == {account_id, extra_account}
    assert set(entry[3]) == {project_id, extra_project}
    with psycopg.connect(dsn) as go:
        assert (
            go.execute(
                "SELECT id FROM hookstride_data.projects WHERE id = ANY(%s::uuid[])",
                ([project_id, extra_project],),
            ).fetchone()
            is None
        )
        assert go.execute(
            "SELECT allocation_id FROM hookstride_data.workspace_intake_grants "
            "WHERE allocation_id = ANY(%s)", ([allocation, other_allocation],),
        ).fetchall() == [(other_allocation,)]
        # Simulate an older Go-only snapshot being restored.
        go.execute(
            "INSERT INTO hookstride_data.projects(id) VALUES (%s), (%s)",
            (project_id, extra_project),
        )
    call_command("process_account_erasure", "--restore-offline")
    with psycopg.connect(dsn) as go:
        assert (
            go.execute(
                "SELECT id FROM hookstride_data.projects WHERE id = ANY(%s::uuid[])",
                ([project_id, extra_project],),
            ).fetchone()
            is None
        )


    # Now erase the previously unrelated tenant using a real, still-open grant.
    # Confirmation must not depend on an operator manually settling it first.
    with psycopg.connect(dsn) as go:
        month, expiry = go.execute(
            "SELECT month, expires_at FROM hookstride_data.workspace_intake_grants "
            "WHERE allocation_id = %s",
            (other_allocation,),
        ).fetchone()
    other_user = User.objects.create_user(
        username="second-erase@example.test", email="second-erase@example.test",
    )
    other_account = Account.objects.create(id=other_workspace, name="Second", slug="second")
    AccountMembership.objects.create(user=other_user, account=other_account, role="owner")
    Project.objects.create(
        id=other_project, account=other_account, name="Second", slug="second",
    )
    WorkspaceGoAllocation.objects.create(
        id=other_allocation, workspace=other_account, epoch=1, units=1,
        source=WorkspaceGoAllocation.Source.FREE, target_id=authority,
        project_ids=[str(other_project)], month=month, expires_at=expiry,
    )
    second_client, _ = session(other_user)
    second_token = request_link(second_client)
    assert second_client.post(
        CONFIRM, {"browser": BROWSER, "token": second_token}, format="json",
    ).status_code == 202
    call_command("process_account_erasure")
    assert WorkspaceGoAllocation.objects.get(pk=other_allocation).consumed == 0
    with psycopg.connect(dsn) as go:
        assert go.execute(
            "SELECT sealed_at IS NOT NULL FROM hookstride_data.workspace_intake_grants "
            "WHERE allocation_id = %s", (other_allocation,),
        ).fetchone() == (True,)
    AccountErasure.objects.filter(user=other_user).update(purge_after=timezone.now())
    call_command("process_account_erasure")
    assert not User.objects.filter(pk=other_user.pk).exists()
    assert not Account.objects.filter(pk=other_workspace).exists()
    assert not Project.objects.filter(pk=other_project).exists()
    with psycopg.connect(dsn) as go:
        assert go.execute(
            "SELECT id FROM hookstride_data.projects WHERE id = %s", (other_project,),
        ).fetchone() is None


def test_unavailable_journal_rolls_back_confirmation_and_allows_retry(customer):
    user, account, _ = customer
    client, session_token = session(user)
    token = request_link(client)
    payload = {"browser": BROWSER, "token": token}
    with patch(
        "apps.security.account_erasure_api.journal_scope",
        side_effect=psycopg.OperationalError("fixture journal unavailable"),
    ):
        assert client.post(CONFIRM, payload, format="json").status_code == 503
    user.refresh_from_db()
    account.refresh_from_db()
    session_token.refresh_from_db()
    assert user.is_active and account.is_active and session_token.is_active
    assert AccountErasure.objects.get(user=user).confirmed_at is None
    with patch("apps.security.account_erasure_api.journal_scope") as journal:
        assert client.post(CONFIRM, payload, format="json").status_code == 202
        journal.assert_called_once()
    user.refresh_from_db()
    assert not user.is_active


def test_offline_restore_blocks_pending_payment_before_go_mutation(customer):
    from apps.controlplane.account_erasure_stores import identity_digest
    from apps.controlplane.management.commands.process_account_erasure import reapply

    user, account, project = customer
    subscription = ProjectSubscription.objects.create(
        project=project, plan_code="team", provider="direct"
    )
    BillingRecord.objects.create(
        subscription=subscription,
        provider="direct",
        external_id="unsettled-restore-fixture",
        amount_minor=2500,
        currency="GHS",
        status="pending",
        occurred_at=timezone.now(),
    )
    with (
        patch(
            "apps.controlplane.management.commands.process_account_erasure.go_project_erasure"
        ) as go,
        pytest.raises(CommandError, match="billing or Go escrow"),
    ):
        reapply(user.pk, identity_digest(user.email), [account.pk], [project.pk])
    go.assert_not_called()
    assert User.objects.filter(pk=user.pk).exists()
    assert Account.objects.filter(pk=account.pk).exists()



@pytest.mark.django_db(transaction=True)
def test_concurrent_typed_erasure_accepts_exactly_once(customer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locking")
    user, account, _ = customer
    client, dashboard_token = session(user)
    payload = {"confirmation_email": user.email}
    contenders = 12
    barrier = Barrier(contenders, timeout=30)

    def remove():
        close_old_connections()
        try:
            contender = APIClient()
            contender.force_authenticate(user=user, token=dashboard_token)
            barrier.wait()
            return contender.delete(START, payload, format="json").status_code
        finally:
            connections.close_all()

    with (
        patch("apps.security.account_erasure_api.journal_scope") as journal,
        ThreadPoolExecutor(max_workers=contenders) as pool,
    ):
        results = list(pool.map(lambda _: remove(), range(contenders)))
        journal.assert_called_once()
    assert results.count(202) == 1
    assert set(results) <= {202, 403, 429}
    user.refresh_from_db()
    account.refresh_from_db()
    assert not user.is_active and not account.is_active
def test_concurrent_confirmation_accepts_exactly_once(customer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locking")
    user, account, _ = customer
    client, dashboard_token = session(user)
    link_token = request_link(client)
    payload = {"browser": BROWSER, "token": link_token}
    contenders = 12
    barrier = Barrier(contenders, timeout=30)

    def confirm():
        close_old_connections()
        try:
            contender = APIClient()
            contender.force_authenticate(user=user, token=dashboard_token)
            barrier.wait()
            return contender.post(CONFIRM, payload, format="json").status_code
        finally:
            connections.close_all()

    with (
        patch("apps.security.account_erasure_api.journal_scope") as journal,
        ThreadPoolExecutor(max_workers=contenders) as pool,
    ):
        results = list(pool.map(lambda _: confirm(), range(contenders)))
        journal.assert_called_once()
    assert results.count(202) == 1
    assert set(results) <= {202, 403, 429}
    user.refresh_from_db()
    account.refresh_from_db()
    assert not user.is_active and not account.is_active
