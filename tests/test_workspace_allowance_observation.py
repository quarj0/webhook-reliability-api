"""The read-only quota route must expose committed usage before reconciliation."""

import hashlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.go_escrow import (
    provision,
    reconcile_open_usage,
    renew_workspace_allowance,
    reserve,
    reserve_remaining_free,
    upgrade_free_to_team,
)
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.go_history_key import fleet_history_token, history_key_digest
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.ingress.models import TestingWorkspaceProject as IsolatedTestingProject
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Account, APIKey, Project, UsageMonthly
from tests.test_go_project_sync import go_intake  # noqa: F401


def workspace(*, commissioned=True):
    account = Account.objects.create(name="Allowance fixture", slug=str(uuid4()))
    return [
        Project.objects.create(
            account=account,
            name=name,
            slug=str(uuid4()),
            monthly_event_quota=100,
            django_admission_epoch=uuid4() if commissioned else None,
        )
        for name in ("Primary", "Sibling")
    ]


def browser(project):
    user = get_user_model().objects.create_user(username=str(uuid4()))
    AccountMembership.objects.create(account=project.account, user=user, role="viewer")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def path(project):
    return f"/control/v2/projects/{project.pk}/allowance/"


@pytest.mark.django_db(transaction=True)
def test_source_only_scope_and_no_usage_creation():
    primary, sibling = workspace(commissioned=False)
    foreign, _ = workspace(commissioned=False)
    testing = IsolatedTestingProject.objects.create(account=primary.account, name="Sandbox")
    client = browser(primary)
    response = client.get(path(sibling))
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    assert response.json()["project"] == str(sibling.pk)
    assert response.json()["workspace"] == str(primary.account_id)
    assert response.json()["environment"] == "production"
    assert response.json()["allowance"]["workspace_allowance_live"] is True
    assert response.json()["allowance"]["workspace_allowance_calendar_used"] == 0
    assert not UsageMonthly.objects.exists()
    assert client.get(path(foreign)).status_code == 404
    assert client.get(path(testing)).status_code == 404
    assert APIClient().get(path(primary)).status_code == 401
    # A commissioned fixture without the current grant cannot claim zero
    # authoritative Go spend, even if all source counters are currently blank.
    primary.django_admission_epoch = uuid4()
    primary.save(update_fields=["django_admission_epoch"])
    unknown = client.get(path(primary)).json()["allowance"]
    assert unknown["workspace_allowance_live"] is False
    current = timezone.localdate().replace(day=1)
    old = (current - timedelta(days=1)).replace(day=1)
    boundary = usage_snapshot(
        primary, observation_complete=True, observation_basis="4" * 64, observation_period=old
    )
    assert boundary["workspace_allowance_live"] is False
    assert boundary["workspace_allowance_observation_basis"] != "4" * 64


@pytest.mark.django_db(transaction=True)
def test_live_committed_allowance_before_source_reconciliation(go_intake, settings):  # noqa: F811
    go, dsn = go_intake
    settings.GO_DASHBOARD_ORIGIN = str(go.base_url).rstrip("/")
    settings.GO_DASHBOARD_READ_TOKEN = "whdr_" + "7" * 64
    # Exact disposable DB only; install the same commissioning schema used
    # by staging. This fixture never reads a deployed credential or database.
    with psycopg.connect(dsn, autocommit=True) as target:
        assert target.info.dbname == "hookstride_data_plane_test"
        assert target.info.host == "127.0.0.1"
        target.execute(
            (
                Path(__file__).resolve().parents[1] / "dataplane/delivery_claim_authority_draft.sql"
            ).read_text()
        )
        target_id = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]

        for plan in ("free", "team", "team-calendar", "flex", "flex-renewal"):
            primary, sibling = workspace()
            foreign, _ = workspace()
            client = browser(primary)
            for project in (primary, sibling):
                target.execute(
                    """INSERT INTO hookstride_data.projects
                       (id,active,monthly_limit,config_expires_at)
                       VALUES(%s,false,100,clock_timestamp()+interval '10 minutes')""",
                    (project.pk,),
                )
            if plan == "free":
                grant = reserve_remaining_free(workspace_id=primary.account_id, target_id=target_id)
            else:
                start = timezone.now()
                end = start + timedelta(days=30)
                subscription = ProjectSubscription.objects.create(
                    project=primary,
                    provider="direct",
                    plan_code=plan.split("-")[0],
                    current_period_end=end if plan == "team" else None,
                    metadata=(
                        {"team_period_start": start.isoformat(), "team_period_used": 0}
                        if plan == "team"
                        else {"flex_credits": 100}
                        if plan.startswith("flex")
                        else {}
                    ),
                )
                calendar_end = datetime(
                    start.year + (start.month == 12),
                    1 if start.month == 12 else start.month + 1,
                    1,
                    tzinfo=UTC,
                )
                if plan == "flex-renewal":
                    month = start.astimezone(UTC).date().replace(day=1)
                    prior = (month - timedelta(days=1)).replace(day=1)
                    previous_expiry = datetime.combine(month, datetime.min.time(), UTC)
                    previous = WorkspaceGoAllocation.objects.create(
                        workspace=primary.account,
                        subscription=subscription,
                        source="flex",
                        target_id=target_id,
                        epoch=1,
                        month=prior,
                        expires_at=previous_expiry,
                        units=60,
                        project_ids=[str(primary.pk), str(sibling.pk)],
                    )
                    target.execute(
                        """INSERT INTO hookstride_data.monthly_usage(project_id,month,accepted)
                           VALUES(%s,%s,3)""",
                        (primary.pk, prior),
                    )
                    target.execute(
                        """INSERT INTO hookstride_data.workspace_intake_grants
                           (workspace_id,month,allocated,consumed,expires_at,allocation_id,allocation_epoch)
                           VALUES(%s,%s,60,3,%s,%s,1)""",
                        (primary.account_id, prior, previous_expiry, previous.pk),
                    )
                    for project in (primary, sibling):
                        target.execute(
                            """INSERT INTO hookstride_data.workspace_intake_projects
                               (project_id,workspace_id) VALUES(%s,%s)""",
                            (project.pk, primary.account_id),
                        )
                        target.execute(
                            """INSERT INTO hookstride_data.workspace_intake_grant_projects
                               (allocation_id,project_id) VALUES(%s,%s)""",
                            (previous.pk, project.pk),
                        )
                    incomplete = client.get(path(primary)).json()["allowance"]
                    assert incomplete["workspace_allowance_live"] is False
                    assert incomplete["workspace_flex_credits_remaining"] == 40
                    grant = renew_workspace_allowance(
                        target,
                        workspace_id=primary.account_id,
                        expected_target_id=target_id,
                    )
                    previous.refresh_from_db()
                    subscription.refresh_from_db()
                    assert previous.consumed == 3 and grant.epoch == 2
                    assert subscription.metadata["flex_credits"] == 97
                    assert grant.units == 97
                elif plan == "team-calendar":
                    # Preserve an already existing legacy calendar Team
                    # reservation. New Team grants require prepaid periods,
                    # so this historical fixture must not use reserve().
                    grant = WorkspaceGoAllocation.objects.create(
                        workspace=primary.account,
                        subscription=subscription,
                        source="team",
                        target_id=target_id,
                        epoch=1,
                        month=start.astimezone(UTC).date().replace(day=1),
                        expires_at=calendar_end,
                        units=60,
                        project_ids=[str(primary.pk), str(sibling.pk)],
                    )
                else:
                    grant = reserve(
                        workspace_id=primary.account_id,
                        allocation_id=uuid4(),
                        subscription_id=subscription.pk,
                        units=60,
                        expires_at=min(start + timedelta(hours=1), calendar_end, end),
                    )
            provision(target, workspace_id=primary.account_id, allocation_id=grant.pk)
            grant.refresh_from_db()
            credentials = {}
            for project in (primary, sibling):
                key, raw = APIKey.issue(project=project, name="Fixture send key")
                dest = uuid4()
                target.execute(
                    """UPDATE hookstride_data.projects SET active=true,
                      delivery_authority_login=current_user::regrole::oid,
                      delivery_publisher_login=current_user::regrole::oid,
                      delivery_authority_epoch=1,delivery_authority_allocation_id=%s,
                      delivery_authority_grant_epoch=%s,delivery_authority_handoff_epoch=%s
                      WHERE id=%s""",
                    (grant.pk, grant.epoch, project.django_admission_epoch, project.pk),
                )
                target.execute(
                    "INSERT INTO hookstride_data.api_keys(project_id,digest) VALUES(%s,%s)",
                    (project.pk, bytes.fromhex(key.key_hash)),
                )
                target.execute(
                    "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                    (project.pk, dest),
                )
                token = fleet_history_token(settings.GO_DASHBOARD_READ_TOKEN, project.pk)
                target.execute(
                    "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) "
                    "VALUES(%s,%s)",
                    (project.pk, history_key_digest(token, project.pk)),
                )
                credentials[project.pk] = raw, dest, token

            before = client.get(path(primary)).json()["allowance"]
            assert before["workspace_allowance_live"] is True
            assert before["workspace_go_events_reconciled"] == 0
            if plan.startswith("flex"):
                assert before["workspace_flex_credits_remaining"] == (
                    97 if plan == "flex-renewal" else 100
                )
                assert before["flex_credits_remaining"] == (0 if plan == "flex-renewal" else 40)
            elif plan == "team":
                assert before["team_periods"][0]["used"] == 0
            else:
                assert before["workspace_allowance_calendar_used"] == 0

            def send(project, idem, credentials=credentials):
                raw, dest, _ = credentials[project.pk]
                return go.post(
                    "/api/v2/events/",
                    headers={
                        "Authorization": f"Bearer {raw}",
                        "Idempotency-Key": idem,
                    },
                    json={
                        "endpoint": str(dest),
                        "event_type": "fixture.allowance",
                        "payload": {"id": idem},
                    },
                )

            first = send(primary, "first")
            assert first.status_code == 201, first.text
            second = send(sibling, "second")
            assert second.status_code == 201, second.text
            duplicate = send(primary, "first")
            assert duplicate.status_code == 200 and duplicate.json()["id"] == first.json()["id"]

            started = time.monotonic()
            response = client.get(path(sibling))
            assert response.status_code == 200
            assert time.monotonic() - started < 3.5
            after = response.json()["allowance"]
            assert after["workspace_allowance_live"] is True
            assert after["workspace_go_usage_observed_at"]
            # Neither source publication nor a second debit was performed.
            assert after["workspace_go_events_reconciled"] == 0
            assert not UsageMonthly.objects.filter(
                project__account=primary.account,
                period_start=grant.month,
            ).exists()
            if plan == "flex-renewal":
                assert (
                    UsageMonthly.objects.get(
                        project=primary, period_start=previous.month
                    ).go_events_ingested
                    == 3
                )
            grant.refresh_from_db()
            assert grant.observed_consumed is None and grant.consumed is None
            if plan.startswith("flex"):
                assert after["workspace_flex_credits_remaining"] == (
                    95 if plan == "flex-renewal" else 98
                )
                assert after["flex_credits_remaining"] == before["flex_credits_remaining"]
            elif plan == "team":
                assert after["team_periods"][0]["used"] == 2
                assert (
                    after["team_periods"][0]["remaining"] == before["team_periods"][0]["remaining"]
                )
            else:
                assert after["workspace_allowance_calendar_used"] == 2
                assert after["workspace_monthly_events"] == 0
            assert after["events_remaining"] == before["events_remaining"]
            assert client.get(path(foreign)).status_code == 404

            raw, _, token = credentials[primary.pk]
            scope = {
                "workspace": str(primary.account_id),
                "allocation": str(grant.pk),
                "target": str(target_id),
                "handoff": str(primary.django_admission_epoch),
                "epoch": str(grant.epoch),
                "scope_hash": hashlib.sha256(
                    "\n".join(sorted(grant.project_ids)).encode()
                ).hexdigest(),
            }
            direct_path = "/internal/v2/history/workspace-allowance/"

            def direct(params, key=token, project=primary.pk, direct_path=direct_path):
                return go.get(
                    direct_path,
                    params=params,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "X-Hookstride-Project": str(project),
                    },
                )

            assert direct(scope).json()["consumed"] == 2
            for name, value in (
                ("workspace", str(foreign.account_id)),
                ("allocation", str(uuid4())),
                ("target", str(uuid4())),
                ("handoff", str(uuid4())),
                ("epoch", "99"),
                ("scope_hash", "0" * 64),
            ):
                assert direct({**scope, name: value}).status_code == 401
            assert direct(scope, key=raw).status_code == 401
            assert direct(scope, project=sibling.pk).status_code == 401
            assert go.get("/api/v2/workspace-allowance/").status_code == 404

            reconcile_open_usage(target, workspace_id=primary.account_id, allocation_id=grant.pk)
            reconciled = client.get(path(primary)).json()["allowance"]
            assert reconciled["workspace_allowance_live"] is True
            assert reconciled["workspace_go_events_reconciled"] == 2
            if plan.startswith("flex"):
                assert reconciled["workspace_flex_credits_remaining"] == (
                    95 if plan == "flex-renewal" else 98
                )
            elif plan == "team":
                assert reconciled["team_periods"][0]["used"] == 2
            else:
                assert reconciled["workspace_allowance_calendar_used"] == 2

            assert (
                before["workspace_allowance_observation_basis"]
                == (reconciled["workspace_allowance_observation_basis"])
            )
            final_used = 2
            if plan == "free":
                # Actual in-month plan upgrade retains the allocation identity
                # and cumulative Free spend, but meters only NEW Team spend.
                start = timezone.now()
                ProjectSubscription.objects.create(
                    project=primary,
                    provider="direct",
                    plan_code="team",
                    current_period_end=start + timedelta(days=30),
                    metadata={"team_period_start": start.isoformat(), "team_period_used": 0},
                )
                upgraded = upgrade_free_to_team(
                    target,
                    workspace_id=primary.account_id,
                    allocation_id=grant.pk,
                    scope=[primary.pk, sibling.pk],
                )
                assert upgraded.pk == grant.pk and upgraded.epoch == grant.epoch
                assert upgraded.free_consumed == 2
                new_plan = client.get(path(primary)).json()["allowance"]
                assert new_plan["workspace_allowance_live"] is True
                assert new_plan["team_periods"][0]["used"] == 0
                assert (
                    new_plan["workspace_allowance_observation_basis"]
                    != (reconciled["workspace_allowance_observation_basis"])
                )
                assert send(primary, "team-after-free").status_code == 201
                charged = client.get(path(primary)).json()["allowance"]
                assert charged["team_periods"][0]["used"] == 1
                reconcile_open_usage(
                    target, workspace_id=primary.account_id, allocation_id=grant.pk
                )
                final_used = 3
            if plan == "flex":
                WorkspaceGoAllocation.objects.filter(pk=grant.pk).update(
                    refund_seal_requested_at=timezone.now(),
                )
                refund = client.get(path(primary)).json()["allowance"]
                assert refund["workspace_allowance_live"] is False
                assert refund["workspace_flex_credits_remaining"] == 40
                assert (
                    refund["workspace_allowance_observation_basis"]
                    != (reconciled["workspace_allowance_observation_basis"])
                )
                expired_at = timezone.now() - timedelta(seconds=1)
                WorkspaceGoAllocation.objects.filter(pk=grant.pk).update(
                    refund_seal_requested_at=None,
                    expires_at=expired_at,
                )
                target.execute(
                    """UPDATE hookstride_data.workspace_intake_grants
                       SET expires_at=%s WHERE allocation_id=%s""",
                    (expired_at, grant.pk),
                )
                expired = client.get(path(primary)).json()["allowance"]
                assert expired["workspace_allowance_live"] is False
                assert expired["workspace_flex_credits_remaining"] == 40

            # Target settlement between source and target snapshots cannot
            # produce a falsely fresh result. Source's last confirmed count
            # stays intact; the UI will mark this value as updating.
            target.execute(
                "UPDATE hookstride_data.workspace_intake_grants "
                "SET sealed_at=clock_timestamp() WHERE allocation_id=%s",
                (grant.pk,),
            )
            stale = client.get(path(primary)).json()["allowance"]
            assert stale["workspace_allowance_live"] is False
            assert stale["workspace_go_events_reconciled"] == final_used
            assert WorkspaceGoAllocation.objects.get(pk=grant.pk).consumed is None
