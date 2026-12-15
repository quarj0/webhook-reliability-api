"""Real disposable PostgreSQL bootstrap and new workspace commissioning."""

import base64
from uuid import uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.webhooks.models import APIKey, Endpoint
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
    with psycopg.connect(dsn) as target:
        identity = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]

    with pytest.raises(CommandError, match="pinned development"):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=uuid4())
    with pytest.raises(CommandError, match="authority is not ready"):
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)

    for _ in range(2):
        call_command("install_go_fleet_authority", apply=True, expected_target_id=identity)
        call_command("commission_go_fleet", apply=True, expected_target_id=identity)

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

    # Password-authenticated restricted worker cannot obtain publication rights.
    with psycopg.connect(dsn, user=roles[0], password=password) as worker:
        assert worker.execute(
            "SELECT has_any_column_privilege(session_user, "
            "'hookstride_data.projects', 'INSERT,UPDATE')"
        ).fetchone() == (False,)
