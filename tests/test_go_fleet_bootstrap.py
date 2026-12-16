"""Real disposable PostgreSQL bootstrap and new workspace commissioning."""

import base64
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane import go_fleet_commission
from apps.controlplane.go_history_key import fleet_history_token, history_key_digest
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.events import go_history
from apps.projects.creation import create_project
from apps.webhooks.models import APIKey, Endpoint, UsageMonthly
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


@pytest.mark.django_db(transaction=True)
def test_install_then_automatically_commission_new_project(
    staging_project, go_intake, monkeypatch, settings,  # noqa: F811
):
    client, dsn = go_intake
    suffix = uuid4().hex[:12]
    roles = tuple(f"fleet_{kind}_{suffix}" for kind in ("worker", "legacy", "publisher"))
    password = uuid4().hex + uuid4().hex
    for name, role in zip(("WORKER_LOGIN", "LEGACY_LOGIN", "PUBLISHER_LOGIN"), roles, strict=True):
        monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_" + name, role)
    monkeypatch.setenv("HOOKSTRIDE_GO_WORKER_DATABASE_PASSWORD", password)
    for kind in ("DELIVERY", "INBOUND"):
        monkeypatch.setenv(
            f"HOOKSTRIDE_GO_{kind}_CONFIG_KEY", base64.b64encode(b"k" * 32).decode(),
        )
    settings.CONTROL_DEFAULT_EVENT_QUOTA = 50_000
    settings.GO_FLEET_HISTORY_KEY = uuid4().hex + uuid4().hex
    settings.GO_DASHBOARD_ORIGIN = str(client.base_url)
    settings.GO_DASHBOARD_PROJECT_ID = ""
    settings.GO_DASHBOARD_READ_TOKEN = ""
    with psycopg.connect(dsn) as target:
        identity = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]

    with pytest.raises(CommandError, match="pinned development"):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=uuid4())
    with pytest.raises(CommandError, match="authority is not ready"):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)

    # Existing dev pilot shells must be reconciled without erasing data.
    archived = staging_project()
    with psycopg.connect(dsn) as target:
        target.execute(
            """INSERT INTO hookstride_data.projects
               (id, active, monthly_limit, config_generation)
               VALUES (%s, false, 0, 1)""",
            (archived.pk,),
        )
    with pytest.raises(CommandError, match="Unmatched or previously fenced"):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
    archived.is_active = False
    archived.save(update_fields=["is_active"])
    with psycopg.connect(dsn) as target:
        target.execute(
            "UPDATE hookstride_data.projects SET active=true WHERE id=%s", (archived.pk,),
        )
    with pytest.raises(CommandError, match="Active Go pilot"):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
    with psycopg.connect(dsn) as target:
        target.execute(
            "UPDATE hookstride_data.projects SET active=false WHERE id=%s", (archived.pk,),
        )
        target.execute(
            """INSERT INTO hookstride_data.api_keys (digest, project_id)
               VALUES (%s,%s)""",
            (b"a" * 32, archived.pk),
        )
    with pytest.raises(CommandError, match="retain credentials or metering history"):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
    with psycopg.connect(dsn) as target:
        target.execute(
            "UPDATE hookstride_data.api_keys SET revoked_at=clock_timestamp() WHERE project_id=%s",
            (archived.pk,),
        )

    for _ in range(2):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT active, config_generation, delivery_authority_epoch
               FROM hookstride_data.projects WHERE id=%s""",
            (archived.pk,),
        ).fetchone() == (False, 1, 0)
        assert target.execute(
            "SELECT revoked_at IS NOT NULL FROM hookstride_data.api_keys WHERE project_id=%s",
            (archived.pk,),
        ).fetchone() == (True,)

    project = staging_project()
    project.monthly_event_quota = None
    project.save(update_fields=["monthly_event_quota"])
    _, raw = APIKey.issue(project=project, name="New user")
    endpoint = Endpoint.objects.create(
        project=project, name="Receiver", url="https://example.com/webhook",
    )
    for _ in range(2):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
        call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)

    project.refresh_from_db()
    assert project.django_admission_epoch is not None
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT active, delivery_authority_epoch, delivery_authority_handoff_epoch
               FROM hookstride_data.projects WHERE id=%s""",
            (project.pk,),
        ).fetchone() == (True, 1, project.django_admission_epoch)
        assert target.execute(
            """SELECT allocated FROM hookstride_data.workspace_intake_grants
               WHERE workspace_id=%s AND sealed_at IS NULL""",
            (project.account_id,),
        ).fetchone() == (50_000,)
    headers = {"Authorization": "Bearer " + raw}
    response = client.post(
        "/api/v2/events/", headers={**headers, "Idempotency-Key": "new-project-smoke"},
        json={"endpoint": str(endpoint.pk), "event_type": "test.created", "payload": {}},
    )
    assert response.status_code == 201, response.text

    # The dashboard reader follows durable ownership, with no pilot ID.
    assert go_history.uses_go_history(project)
    event_id = response.json()["id"]
    assert go_history._read(project, f"events/{event_id}/")["id"] == event_id
    token = fleet_history_token(settings.GO_FLEET_HISTORY_KEY, project.pk)
    other_project = staging_project()
    other_token = fleet_history_token(settings.GO_FLEET_HISTORY_KEY, other_project.pk)
    assert token != other_token
    with psycopg.connect(dsn) as target:
        assert target.execute(
            "SELECT digest FROM hookstride_data.dashboard_read_keys WHERE project_id=%s",
            (project.pk,),
        ).fetchone() == (history_key_digest(token, project.pk),)
    auth = {"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(project.pk)}
    assert client.get(f"/api/v1/events/{event_id}/", headers=auth).status_code == 200
    assert client.get(f"/api/v2/events/{event_id}/", headers=auth).status_code == 401
    auth["X-Hookstride-Project"] = str(other_project.pk)
    assert client.get(f"/api/v1/events/{event_id}/", headers=auth).status_code == 401
    auth = {"Authorization": f"Bearer {other_token}", "X-Hookstride-Project": str(project.pk)}
    assert client.get(f"/api/v1/events/{event_id}/", headers=auth).status_code == 401

    # Password-authenticated restricted worker cannot obtain publication rights.
    with psycopg.connect(dsn, user=roles[0], password=password) as worker:
        assert worker.execute(
            "SELECT has_any_column_privilege(session_user, "
            "'hookstride_data.projects', 'INSERT,UPDATE')"
        ).fetchone() == (False,)

    # A new paid project joins the current grant, without replacing it or its usage.
    ProjectSubscription.objects.create(
        project=other_project, provider="direct", plan_code="flex",
        metadata={"flex_credits": 3},
    )
    _, paid_key = APIKey.issue(project=other_project, name="Paid")
    paid_endpoint = Endpoint.objects.create(
        project=other_project, name="Paid", url="https://example.com/webhook",
    )
    call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    grant = WorkspaceGoAllocation.objects.get(workspace_id=other_project.account_id)
    assert grant.units == 3

    def accept(key, destination, idem):
        return client.post(
            "/api/v2/events/",
            headers={"Authorization": "Bearer " + key, "Idempotency-Key": idem},
            json={"endpoint": str(destination.pk), "event_type": "test.created", "payload": {}},
        )

    assert accept(paid_key, paid_endpoint, "paid-original-1").status_code == 201
    added = create_project(
        account_id=other_project.account_id, name="Added project", slug="added-project",
    )
    _, added_key = APIKey.issue(project=added, name="Added")
    added_endpoint = Endpoint.objects.create(
        project=added, name="Added", url="https://example.com/webhook",
    )
    for _ in range(2):
        call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    added.refresh_from_db()
    other_project.refresh_from_db()
    grant.refresh_from_db()
    assert added.django_admission_epoch == other_project.django_admission_epoch
    assert set(grant.project_ids) == {str(other_project.pk), str(added.pk)}
    assert grant.units == 3
    assert WorkspaceGoAllocation.objects.filter(workspace_id=added.account_id).count() == 1
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT allocated, consumed FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id=%s""",
            (grant.pk,),
        ).fetchone() == (3, 1)
    assert accept(added_key, added_endpoint, "paid-added-1").status_code == 201

    # Archiving a project must not release the credit it already consumed.
    added.is_active = False
    added.save(update_fields=["is_active"])
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    assert accept(added_key, added_endpoint, "archived-rejected").status_code >= 400
    with psycopg.connect(dsn) as target:
        assert target.execute(
            "SELECT active FROM hookstride_data.projects WHERE id=%s", (added.pk,),
        ).fetchone() == (False,)
        assert target.execute(
            """SELECT allocated, consumed FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id=%s""",
            (grant.pk,),
        ).fetchone() == (3, 2)
    replacement = create_project(
        account_id=other_project.account_id, name="Replacement", slug="replacement",
    )
    _, replacement_key = APIKey.issue(project=replacement, name="Replacement")
    replacement_endpoint = Endpoint.objects.create(
        project=replacement, name="Replacement", url="https://example.com/webhook",
    )
    for _ in range(2):
        call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    grant.refresh_from_db()
    assert set(grant.project_ids) == {
        str(other_project.pk), str(added.pk), str(replacement.pk),
    }
    assert accept(replacement_key, replacement_endpoint, "replacement-last").status_code == 201
    rejected = accept(paid_key, paid_endpoint, "paid-original-over-limit")
    assert rejected.status_code in (402, 429), rejected.text
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT allocated, consumed FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id=%s""",
            (grant.pk,),
        ).fetchone() == (3, 3)

    # Free customers can replace their only project without restarting the monthly allowance.
    free_grant = WorkspaceGoAllocation.objects.get(workspace_id=project.account_id)
    project.is_active = False
    project.save(update_fields=["is_active"])
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    free_grant.refresh_from_db()
    assert free_grant.consumed is None
    assert free_grant.observed_consumed == 1
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT allocated, consumed, sealed_at IS NULL
               FROM hookstride_data.workspace_intake_grants WHERE allocation_id=%s""",
            (free_grant.pk,),
        ).fetchone() == (50_000, 1, True)
    assert accept(raw, endpoint, "free-archived").status_code >= 400
    free_replacement = create_project(
        account_id=project.account_id, name="Free replacement", slug="free-replacement",
    )
    _, free_key = APIKey.issue(project=free_replacement, name="Replacement")
    free_endpoint = Endpoint.objects.create(
        project=free_replacement, name="Replacement", url="https://example.com/webhook",
    )
    for _ in range(2):
        call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    free_grant.refresh_from_db()
    free_replacement.refresh_from_db()
    assert free_replacement.django_admission_epoch == project.django_admission_epoch
    assert set(free_grant.project_ids) == {str(project.pk), str(free_replacement.pk)}
    assert WorkspaceGoAllocation.objects.filter(workspace_id=project.account_id).count() == 1
    # The existing dashboard action must submit against public Go v2 with the
    # customer's key, never a private history token or legacy Django delivery.
    developer = get_user_model().objects.create_user(
        username="fleet-developer@example.net", email="fleet-developer@example.net",
    )
    AccountMembership.objects.create(
        account=free_replacement.account, user=developer, role=AccountMembership.Role.DEVELOPER,
    )
    _, control_token = ControlToken.issue(
        user=developer, name="Fleet test", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {control_token}")
    url = (
        f"/control/v2/projects/{free_replacement.pk}/destinations/"
        f"{free_endpoint.pk}/go-test/"
    )
    body = {"request_id": str(uuid4())}
    assert control.post(
        url, body, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY=paid_key,
    ).status_code == 400
    first = control.post(
        url, body, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY=free_key,
    )
    assert first.status_code == 202, first.data
    repeated = control.post(
        url, body, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY=free_key,
    )
    assert repeated.status_code == 202 and repeated.data == first.data
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT allocated, consumed FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id=%s""",
            (free_grant.pk,),
        ).fetchone() == (50_000, 2)

    # Reconcile actual usage, then simulate an authorized purchase replacing
    # Free entitlement. Its old grant seals and the purchased successor opens.
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    free_grant.refresh_from_db()
    assert free_grant.observed_consumed == 2
    subscription = ProjectSubscription.objects.get(project=free_replacement)
    subscription.plan_code = "flex"
    subscription.metadata = {"flex_credits": 25_000}
    subscription.save(update_fields=["plan_code", "metadata"])
    publish = go_fleet_commission._publish

    def interrupt_successor(target, allocation, *args, **kwargs):
        if allocation.workspace_id == free_grant.workspace_id:
            raise GoEscrowConflict("Injected interruption before successor publication.")
        return publish(target, allocation, *args, **kwargs)

    with (
        patch.object(go_fleet_commission, "_publish", side_effect=interrupt_successor),
        pytest.raises(CommandError, match="ownership or billing reconciliation"),
    ):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    pending = WorkspaceGoAllocation.objects.get(
        workspace_id=free_grant.workspace_id, consumed__isnull=True,
    )
    assert pending.pk != free_grant.pk
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT consumed, admission_ready FROM hookstride_data.workspace_intake_grants
               WHERE allocation_id=%s""",
            (pending.pk,),
        ).fetchone() == (0, False)
    assert accept(free_key, free_endpoint, "pending-successor-rejected").status_code >= 400
    for _ in range(2):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
        free_grant.refresh_from_db()
        assert free_grant.consumed == 2
        assert free_grant.project_usage == {str(project.pk): 1, str(free_replacement.pk): 1}
    successor = WorkspaceGoAllocation.objects.get(
        workspace_id=free_grant.workspace_id, consumed__isnull=True,
    )
    assert successor.pk == pending.pk
    assert successor.epoch == free_grant.epoch + 1
    assert successor.source == "flex" and successor.units == 25_000
    assert successor.observed_consumed == 0
    subscription.refresh_from_db()
    assert subscription.metadata["flex_credits"] == 25_000
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT consumed, sealed_at IS NOT NULL
               FROM hookstride_data.workspace_intake_grants WHERE allocation_id=%s""",
            (free_grant.pk,),
        ).fetchone() == (2, True)
        assert target.execute(
            """SELECT allocated, consumed, admission_ready, sealed_at IS NULL
               FROM hookstride_data.workspace_intake_grants WHERE allocation_id=%s""",
            (successor.pk,),
        ).fetchone() == (25_000, 0, True, True)
    assert accept(free_key, free_endpoint, "paid-successor-1").status_code == 201
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    successor.refresh_from_db()
    assert successor.observed_consumed == 1
    assert successor.project_usage == {str(free_replacement.pk): 1}
    assert UsageMonthly.objects.get(
        project=free_replacement, period_start=successor.month,
    ).go_events_ingested == 2
    assert WorkspaceGoAllocation.objects.filter(workspace_id=free_grant.workspace_id).count() == 2

    # A changed prepaid Team window must not keep the previous window spendable.
    team_project = staging_project()
    team_project.monthly_event_quota = 10
    team_project.save(update_fields=["monthly_event_quota"])
    now = timezone.now()
    initial_end = now + timedelta(minutes=5)
    team = ProjectSubscription.objects.create(
        project=team_project, provider="direct", plan_code="team",
        current_period_end=initial_end,
        metadata={"team_period_start": (initial_end - timedelta(days=30)).isoformat()},
    )
    _, team_key = APIKey.issue(project=team_project, name="Team")
    team_endpoint = Endpoint.objects.create(
        project=team_project, name="Team", url="https://example.com/team",
    )
    call_command("prepare_go_fleet", apply=True, expected_target_id=identity)
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    team_first = WorkspaceGoAllocation.objects.get(workspace_id=team_project.account_id)
    assert team_first.units == 10
    assert accept(team_key, team_endpoint, "team-first").status_code == 201

    # Simulate the authoritative billing period having advanced. No real
    # charge or provider request occurs in the disposable fixture.
    new_end = now + timedelta(days=30) - timedelta(minutes=1)
    team.current_period_end = new_end
    team.metadata = {"team_period_start": (new_end - timedelta(days=30)).isoformat()}
    team.save(update_fields=["current_period_end", "metadata"])
    for _ in range(2):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    team_first.refresh_from_db()
    team_next = WorkspaceGoAllocation.objects.get(
        workspace_id=team_project.account_id, consumed__isnull=True,
    )
    assert team_first.consumed == 1
    assert team_next.pk != team_first.pk and team_next.units == 10
    assert team_next.period_start != team_first.period_start
    assert accept(team_key, team_endpoint, "team-next").status_code == 201
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    team_next.refresh_from_db()
    assert team_next.observed_consumed == 1

    # Team expiry permits the ordinary Free policy, not a new paid reservation.
    team.current_period_end = now - timedelta(seconds=1)
    team.status = ProjectSubscription.Status.PAST_DUE
    team.save(update_fields=["current_period_end", "status"])
    team_project.monthly_event_quota = 50_000
    team_project.save(update_fields=["monthly_event_quota"])
    for _ in range(2):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    team_next.refresh_from_db()
    downgraded = WorkspaceGoAllocation.objects.get(
        workspace_id=team_project.account_id, consumed__isnull=True,
    )
    assert team_next.consumed == 1
    assert downgraded.source == "free" and downgraded.units == 50_000
    assert accept(team_key, team_endpoint, "team-downgraded").status_code == 201
    call_command("commission_go_fleet", apply=True, expected_target_id=identity)
    downgraded.refresh_from_db()
    assert downgraded.observed_consumed == 1
    assert UsageMonthly.objects.get(
        project=team_project, period_start=downgraded.month,
    ).go_events_ingested == 3

