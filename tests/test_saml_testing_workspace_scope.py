"""Real signed workspace SAML proof cannot escape the persisted Testing namespace."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.urls import clear_url_caches
from django.utils import timezone

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import AccountMembership, UserMFA
from apps.destinations.models import ReceiverDispositionIntent
from apps.ingress.models import TestingWorkspaceProject, TestingWorkspaceSimulation
from apps.security import saml_scope
from apps.security.models import WorkspaceSAMLBinding, WorkspaceSAMLConfiguration
from apps.security.saml_identity import subject_digest
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Endpoint, Event
from tests.test_saml_workspace_login import _complete, _start_and_sign, configured  # noqa: F401

pytestmark = pytest.mark.django_db


def _testing_path(workspace):
    return f"/control/v2/testing/workspaces/{workspace.pk}/projects/"


def _signed_client(fixture, tmp_path):
    client, acs, payload = _start_and_sign(fixture, tmp_path)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert accepted.status_code == 302, accepted.content
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = _complete(client, challenge)
    assert completed.status_code == 200, completed.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {completed.data['token']}")
    return client


def test_signed_saml_exact_testing_workspace_and_no_production_or_global_escape(
    configured, tmp_path, settings  # noqa: F811
):  # noqa: F811
    workspace, other, own_prod, other_prod, member, *_ = configured
    settings.TESTING_WORKSPACE_STAGING = True
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = True
    settings.ROOT_URLCONF = "config.api_urls"
    clear_url_caches()
    client = _signed_client(configured, tmp_path)
    path = _testing_path(workspace)
    assert client.get(path, secure=True).status_code == 200
    created = client.post(path, {"name": "SAML testing"}, format="json", secure=True)
    assert created.status_code == 201, created.content
    own_test = created.data["id"]
    foreign_test = TestingWorkspaceProject.objects.create(account=other, name="Foreign testing")
    assert client.get(_testing_path(other), secure=True).status_code == 403
    assert client.get(path + f"{foreign_test.pk}/", secure=True).status_code == 403
    assert client.get(path + f"{own_prod.pk}/", secure=True).status_code == 403
    assert client.get(f"/control/v2/projects/{own_test}/", secure=True).status_code == 403
    assert client.get(f"/control/v2/projects/{other_prod.pk}/", secure=True).status_code == 403
    assert (
        client.get("/control/v2/security/authenticator/backup-passkeys/", secure=True).status_code
        == 403
    )
    before = Event.objects.count()
    receipt = client.post(
        path + f"{own_test}/simulations/", {"request_id": str(uuid4())}, format="json", secure=True
    )
    assert receipt.status_code == 201, receipt.content
    assert TestingWorkspaceSimulation.objects.filter(project_id=own_test).count() == 1
    assert Event.objects.count() == before
    # Account-wide team administration is permitted only inside the bound
    # workspace; even a second owned workspace and global owner transfer stay denied.
    workspace_path = f"/control/v2/workspaces/{workspace.pk}/"
    team_member = AccountMembership.objects.create(
        account=workspace,
        user=get_user_model().objects.create_user(username="team-member"),
        role=AccountMembership.Role.VIEWER,
    )
    assert client.get(workspace_path + "team/", secure=True).status_code == 200
    assert client.get(f"/control/v2/workspaces/{other.pk}/team/", secure=True).status_code == 403
    assert client.post(workspace_path + f"members/{team_member.pk}/",
        {"action": "role", "role": "developer"}, format="json", secure=True).status_code == 200
    assert client.post(f"/control/v2/workspaces/{other.pk}/members/{team_member.pk}/",
        {"action": "remove"}, format="json", secure=True).status_code == 403
    assert client.post(
        workspace_path + "owner/transfer/", {}, format="json", secure=True
    ).status_code == 403
    team_member.refresh_from_db()
    assert team_member.role == AccountMembership.Role.DEVELOPER and team_member.is_active
    # A scoped viewer has the same read-only Testing rights as an ordinary
    # viewer; SAML cannot upgrade its role to create resources or simulations.
    viewer = get_user_model().objects.create_user(username="testing-viewer")
    viewer_member = AccountMembership.objects.create(
        account=workspace,
        user=viewer,
        role=AccountMembership.Role.VIEWER,
    )
    UserMFA.objects.create(user=viewer, encrypted_secret="fixture", confirmed_at=timezone.now())
    config = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    binding = WorkspaceSAMLBinding.objects.create(
        membership=viewer_member,
        configuration=config,
        configuration_revision=config.revision,
        trust_updated_at=config.updated_at,
        subject_digest=subject_digest("viewer-fixture"),
        membership_updated_at=viewer_member.updated_at,
    )
    viewer_raw = _issue_scoped_token(binding, None)["token"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {viewer_raw}")
    assert client.get(path, secure=True).status_code == 200
    assert client.post(path, {"name": "Denied"}, format="json", secure=True).status_code == 403
    assert (
        client.post(
            path + f"{own_test}/simulations/",
            {"request_id": str(uuid4())},
            format="json",
            secure=True,
        ).status_code
        == 403
    )


def test_testing_rechecks_exact_contract_after_authentication_before_mutation(
    configured, tmp_path, settings, monkeypatch  # noqa: F811
):  # noqa: F811
    workspace, *_ = configured
    settings.TESTING_WORKSPACE_STAGING = True
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = True
    settings.ROOT_URLCONF = "config.api_urls"
    clear_url_caches()
    client = _signed_client(configured, tmp_path)
    original = saml_scope.enforce_saml_scope

    def revoke_after_first_check(request, token):
        original(request, token)
        if request.path.startswith("/control/v2/testing/"):
            WorkspaceEnterpriseContract.objects.filter(workspace=workspace).update(status="revoked")

    monkeypatch.setattr(saml_scope, "enforce_saml_scope", revoke_after_first_check)
    result = client.post(
        _testing_path(workspace), {"name": "Denied after revocation"}, format="json", secure=True
    )
    assert result.status_code == 401, result.content
    assert not TestingWorkspaceProject.objects.filter(account=workspace).exists()



@pytest.mark.parametrize("operation", ["role", "rename", "delete"])
def test_workspace_mutation_rechecks_contract_after_authentication(
    configured, tmp_path, settings, monkeypatch, operation  # noqa: F811
):
    workspace, *_ = configured
    settings.ROOT_URLCONF = "config.api_urls"
    clear_url_caches()
    target = AccountMembership.objects.create(
        account=workspace, user=get_user_model().objects.create_user(username="stale-saml-team"),
        role=AccountMembership.Role.VIEWER,
    )
    client = _signed_client(configured, tmp_path)
    path = f"/control/v2/workspaces/{workspace.pk}/"
    original = saml_scope.enforce_saml_scope

    def revoke_after_first_check(request, token):
        original(request, token)
        WorkspaceEnterpriseContract.objects.filter(workspace=workspace).update(status="revoked")

    monkeypatch.setattr(saml_scope, "enforce_saml_scope", revoke_after_first_check)
    if operation == "role":
        result = client.post(path + f"members/{target.pk}/", {"action": "role", "role": "admin"},
                             format="json", secure=True)
    elif operation == "rename":
        result = client.patch(path, {"name": "Denied rename"}, format="json", secure=True)
    else:
        result = client.delete(path, {"confirmation_name": workspace.name},
                               format="json", secure=True)
    assert result.status_code == 401, result.content
    target.refresh_from_db()
    assert target.role == AccountMembership.Role.VIEWER
    original_name = workspace.name
    workspace.refresh_from_db()
    assert workspace.is_active and workspace.name == original_name

def test_signed_enterprise_delivery_policy_stays_inside_workspace(configured, tmp_path):  # noqa: F811
    _, _, project, foreign, *_ = configured
    for entry in (project, foreign):
        entry.django_admission_epoch = uuid4()
        entry.save(update_fields=["django_admission_epoch"])
    endpoint = Endpoint.objects.create(project=project, name="Own", url="https://example.com")
    opposite = Endpoint.objects.create(project=foreign, name="Foreign", url="https://example.net")
    root = f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/delivery-policy/"
    cross = f"/control/v2/projects/{foreign.pk}/destinations/{opposite.pk}/delivery-policy/"
    client = _signed_client(configured, tmp_path)
    current = client.get(root, secure=True)
    assert current.status_code == 200, current.content
    data = {
        "version": 1, "concurrency": None,
        "rate": {"requests": 1, "period_seconds": 1, "burst": 1},
    }
    saved = client.put(root, data, format="json", secure=True, HTTP_IF_MATCH=current["ETag"])
    assert saved.status_code == 202, saved.content
    assert client.get(cross, secure=True).status_code == 403
    wrong = client.put(cross, data, format="json", secure=True, HTTP_IF_MATCH=current["ETag"])
    assert wrong.status_code == 403

def test_signed_enterprise_receiver_disposition_stays_in_its_workspace(configured, tmp_path):  # noqa: F811
    _, _, project, foreign, *_ = configured
    for entry in (project, foreign):
        entry.django_admission_epoch = uuid4()
        entry.save(update_fields=["django_admission_epoch"])
    endpoint = Endpoint.objects.create(project=project, name="Own", url="https://example.com")
    opposite = Endpoint.objects.create(project=foreign, name="Foreign", url="https://example.net")
    event_id = uuid4()
    root = (
        f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/"
        f"events/{event_id}/receiver-disposition/"
    )
    cross = (
        f"/control/v2/projects/{foreign.pk}/destinations/{opposite.pk}/"
        f"events/{event_id}/receiver-disposition/"
    )
    client = _signed_client(configured, tmp_path)
    request = {
        "event_id": str(event_id), "request_id": str(uuid4()), "receiver_generation": 4,
        "action": "discard", "confirm": "discard_accepted_event",
    }
    proof = {
        "receiver_generation": 4, "matches_configured_receiver": True,
        "live_lease": False, "wire_contract_proven": False, "destination_active": True,
    }
    with patch(
        "apps.destinations.receiver_disposition.read_disposition_hold", return_value=proof,
    ):
        local = client.post(root, request, format="json", secure=True)
        assert local.status_code == 202, local.content
        remote = client.post(cross, request, format="json", secure=True)
        assert remote.status_code == 403, remote.content
    own_receipts = ReceiverDispositionIntent.objects.filter(endpoint=endpoint, event_id=event_id)
    assert own_receipts.count() == 1
    assert not ReceiverDispositionIntent.objects.filter(endpoint=opposite).exists()
