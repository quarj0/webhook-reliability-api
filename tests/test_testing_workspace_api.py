from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import clear_url_caches
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.ingress.models import TestingWorkspaceProject, TestingWorkspaceSimulation
from apps.ingress.tasks import prune_testing_simulations
from apps.webhooks.models import Account, Event, Project
from config.testing_workspace_settings import (
    DEV_API_HOST,
    DEV_FRONTEND_HOST,
    workspace_configuration,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def workspace(settings):
    verified_hosts = [DEV_API_HOST, DEV_FRONTEND_HOST]
    settings.TESTING_WORKSPACE_STAGING = workspace_configuration(hosts=verified_hosts)
    settings.ROOT_URLCONF = "config.api_urls"
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = settings.TESTING_WORKSPACE_STAGING
    clear_url_caches()
    account = Account.objects.create(name="Isolated Testing", slug="workspace-testing-api")
    return account


def client(workspace, role):
    user = get_user_model().objects.create_user(username=str(uuid4()))
    member = AccountMembership.objects.create(account=workspace, user=user, role=role)
    if role == AccountMembership.Role.OWNER:
        UserMFA.objects.create(
            user=user,
            encrypted_secret="not-a-provider-key",
            confirmed_at=timezone.now(),
        )
    _, token = ControlToken.issue(
        user=user,
        name="Testing API fixture",
        expires_at=timezone.now() + timedelta(hours=4),
        mfa_verified=role == AccountMembership.Role.OWNER,
    )
    browser = APIClient()
    browser.credentials(HTTP_AUTHORIZATION="Bearer " + token)
    return browser, member, token


def project_url(workspace):
    return f"/control/v2/testing/workspaces/{workspace.pk}/projects/"


def test_testing_projects_use_persisted_isolated_ids(workspace, settings):
    owner, _, token = client(workspace, AccountMembership.Role.OWNER)
    projects = project_url(workspace)
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = False
    assert owner.get(projects).status_code == 404
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = True
    assert APIClient().get(projects).status_code == 401
    assert (
        owner.post(
            projects, {"name": "One", "environment": "production"}, format="json"
        ).status_code
        == 400
    )
    created = owner.post(projects, {"name": "One"}, format="json")
    assert created.status_code == 201, created.data
    assert created["Cache-Control"] == "private, no-store"
    row = created.json()
    detail = projects + row["id"] + "/"
    assert row["environment"] == "testing"
    assert row["account_id"] == str(workspace.pk)
    assert not Project.objects.filter(pk=row["id"]).exists()
    assert owner.get(f"/control/v2/projects/{row['id']}/").status_code == 404
    assert owner.get(f"/control/v2/projects/{row['id']}/incoming/sources/").status_code == 404
    production = Project.objects.create(account=workspace, name="Production", slug="prod")
    assert owner.get(projects + str(production.pk) + "/").status_code == 404

    other_browser = APIClient()
    other_browser.credentials(HTTP_AUTHORIZATION="Bearer " + token)
    assert other_browser.get(projects).json()["projects"] == [row]
    assert owner.patch(detail, {"name": "Renamed"}, format="json").status_code == 200
    assert other_browser.get(detail).json()["name"] == "Renamed"
    assert owner.delete(detail, {"name": "One"}, format="json").status_code == 409
    assert owner.delete(detail, {"name": "Renamed"}, format="json").status_code == 204
    assert other_browser.get(detail).status_code == 404
    assert Project.objects.filter(pk=production.pk).exists()

    settings.TESTING_WORKSPACE_STAGING = False
    settings.ROOT_URLCONF = "config.urls"
    clear_url_caches()
    assert owner.get(projects).status_code == 404


def test_testing_project_and_receipt_authority_revocation_and_limits(
    workspace,
    monkeypatch,
    settings,
):
    owner, _, _ = client(workspace, AccountMembership.Role.OWNER)
    dev, membership, _ = client(workspace, AccountMembership.Role.DEVELOPER)
    viewer, _, _ = client(workspace, AccountMembership.Role.VIEWER)
    another = Account.objects.create(name="Another workspace", slug="another-testing-workspace")
    foreign, _, _ = client(another, AccountMembership.Role.DEVELOPER)
    projects = project_url(workspace)
    assert dev.post(projects, {"name": "One"}, format="json").status_code == 403
    assert foreign.get(projects).status_code == 404
    created = owner.post(projects, {"name": "First"}, format="json")
    assert created.status_code == 201, created.data
    row = created.json()
    assert owner.post(projects, {"name": "First"}, format="json").status_code == 409
    receipts = projects + row["id"] + "/simulations/"
    cross = project_url(another) + row["id"] + "/simulations/"
    assert foreign.get(cross).status_code == 404
    request_id = str(uuid4())
    assert viewer.post(receipts, {"request_id": request_id}, format="json").status_code == 403
    assert (
        dev.post(
            receipts,
            {"request_id": request_id, "destination": "https://somewhere.invalid"},
            format="json",
        ).status_code
        == 400
    )
    monkeypatch.setattr("apps.ingress.testing_workspace_api.MAX_RETAINED_PER_PROJECT", 1)
    count = Event.objects.count()
    before = dev.post(receipts, {"request_id": request_id}, format="json")
    assert before.status_code == 201
    duplicate = dev.post(receipts, {"request_id": request_id}, format="json")
    assert duplicate.status_code == 200
    assert duplicate.json() == before.json()
    assert dev.post(receipts, {"request_id": str(uuid4())}, format="json").status_code == 429
    assert viewer.get(receipts).json()["results"] == [before.json()]
    assert Event.objects.count() == count
    membership.is_active = False
    membership.save(update_fields=["is_active"])
    assert dev.get(receipts).status_code == 404
    assert dev.post(receipts, {"request_id": request_id}, format="json").status_code == 404


def test_testing_expiry_is_exact_and_prunes_inactive_workspaces(workspace, settings, monkeypatch):
    owner, _, _ = client(workspace, AccountMembership.Role.OWNER)
    project = TestingWorkspaceProject.objects.create(account=workspace, name="Isolated")
    clock = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: clock)
    receipts = project_url(workspace) + str(project.pk) + "/simulations/"
    cutoff = clock + timedelta(hours=48)
    row = TestingWorkspaceSimulation.objects.create(
        project=project,
        request_id=uuid4(),
        submitted_at=clock,
        expires_at=cutoff,
    )
    remaining = TestingWorkspaceSimulation.objects.create(
        project=project,
        request_id=uuid4(),
        submitted_at=clock + timedelta(seconds=1),
        expires_at=cutoff + timedelta(seconds=1),
    )
    clock = cutoff - timedelta(microseconds=1)
    # Use a fresh token when moving time forward by almost two days.
    owner, _, _ = client(workspace, AccountMembership.Role.OWNER)
    assert any(receipt["id"] == str(row.pk) for receipt in owner.get(receipts).json()["results"])
    clock = cutoff
    assert [r["id"] for r in owner.get(receipts).json()["results"]] == [str(remaining.pk)]
    assert owner.get(receipts, {"after": str(row.pk)}).status_code == 404

    workspace.is_active = False
    workspace.save(update_fields=["is_active"])
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = False
    settings.TESTING_WORKSPACE_STAGING = False
    assert prune_testing_simulations() == 0
    settings.TESTING_WORKSPACE_STAGING = True
    assert prune_testing_simulations() == 1
    assert not TestingWorkspaceSimulation.objects.filter(pk=row.pk).exists()
    assert TestingWorkspaceSimulation.objects.filter(pk=remaining.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_testing_rechecks_committed_revocation_after_http_authentication(workspace, monkeypatch):
    """The actor's identity alone is insufficient once the session is revoked."""
    from threading import Thread

    from django.db import close_old_connections

    from apps.ingress import testing_workspace_api

    owner, _, _ = client(workspace, AccountMembership.Role.OWNER)
    original = testing_workspace_api._workspace
    revoked = []

    def commit_revocation(request, *args, **kwargs):
        token_id = request.auth.pk

        def revoke():
            close_old_connections()
            try:
                revoked.append(
                    ControlToken.objects.filter(pk=token_id).update(
                        is_active=False,
                        revoked_at=timezone.now(),
                    )
                )
            finally:
                close_old_connections()

        worker = Thread(target=revoke)
        worker.start()
        worker.join(timeout=5)
        assert not worker.is_alive() and revoked == [1]
        return original(request, *args, **kwargs)

    monkeypatch.setattr(testing_workspace_api, "_workspace", commit_revocation)
    response = owner.post(project_url(workspace), {"name": "Must not create"}, format="json")
    assert response.status_code == 401
    assert not TestingWorkspaceProject.objects.filter(account=workspace).exists()


def test_global_testing_same_plan_and_paid_workspace_capacity(workspace, settings):
    from apps.controlplane.models import ProjectSubscription

    another = Account.objects.create(
        name="Second Free workspace", slug="global-testing-second-free"
    )
    paid = Account.objects.create(name="Flex workspace", slug="global-testing-flex")
    prod = Project.objects.create(account=paid, name="Billing reference", slug="billing-reference")
    ProjectSubscription.objects.create(
        project=prod,
        provider="manual",
        plan_code="flex",
        status="active",
        metadata={"flex_credits": 100},
    )
    first, _, _ = client(workspace, AccountMembership.Role.OWNER)
    second, membership, _ = client(another, AccountMembership.Role.OWNER)
    flex, _, _ = client(paid, AccountMembership.Role.OWNER)
    for account, browser in ((workspace, first), (another, second)):
        root = project_url(account)
        assert browser.get(root).json()["limit"] == 1
        assert browser.post(root, {"name": "Testing"}, format="json").status_code == 201
        assert browser.post(root, {"name": "Over limit"}, format="json").status_code == 409
    assert first.get(project_url(another)).status_code == 404
    assert second.get(project_url(workspace)).status_code == 404
    assert flex.get(project_url(paid)).json()["limit"] == 3
    for index in range(3):
        assert (
            flex.post(project_url(paid), {"name": f"Testing {index}"}, format="json").status_code
            == 201
        )
    assert flex.post(project_url(paid), {"name": "Over limit"}, format="json").status_code == 409
    assert Project.objects.filter(account=paid).count() == 1
    membership.is_active = False
    membership.save(update_fields=["is_active"])
    assert second.get(project_url(another)).status_code == 404


def test_production_contract_does_not_expand_testing(workspace):
    from apps.billing.models import WorkspaceEnterpriseContract

    now = timezone.now()
    WorkspaceEnterpriseContract.objects.create(
        workspace=workspace, reference="prod-only", project_limit=10,
        valid_from=now, valid_until=now + timedelta(days=30),
    )
    owner, _, _ = client(workspace, AccountMembership.Role.OWNER)
    url = project_url(workspace)
    assert owner.get(url).data["limit"] == 1
    assert owner.post(url, {"name": "One"}, format="json").status_code == 201
    assert owner.post(url, {"name": "Two"}, format="json").status_code == 409
