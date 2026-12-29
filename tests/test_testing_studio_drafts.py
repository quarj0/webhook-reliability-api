from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import clear_url_caches
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserPublicIdentity
from apps.destinations import models as draft_models
from apps.ingress import models as testing
from apps.webhooks.models import Account, Endpoint, Event, Project

pytestmark = pytest.mark.django_db


@pytest.fixture
def scope(settings):
    settings.SECRET_KEY = "fixture-only-testing-studio-encryption-root-" * 2
    settings.TESTING_WORKSPACE_STAGING = True
    settings.TESTING_WORKSPACE_SIMULATION_ENABLED = True
    settings.ROOT_URLCONF = "config.api_urls"
    clear_url_caches()
    account = Account.objects.create(name="Testing", slug="testing-draft")
    user = get_user_model().objects.create_user(username="testing-draft")
    member = AccountMembership.objects.create(account=account, user=user, role="developer")
    project = testing.TestingWorkspaceProject.objects.create(account=account, name="QA")
    destination = testing.TestingWorkspaceDestination.objects.create(
        project=project, name="QA receiver", url="https://fixture.invalid", signing_ciphertext="",
    )
    source = testing.TestingWorkspaceSource.objects.create(
        project=project, name="QA source", provider="custom",
    )
    return account, user, member, project, destination, source


def browser(account, user, *, environment="testing", actor=None):
    token, raw = ControlToken.issue(
        user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(minutes=10),
    )
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION="Bearer " + raw,
        HTTP_X_HOOKSTRIDE_STUDIO_ACTOR=str(UserPublicIdentity.for_user(actor or user)),
        HTTP_X_HOOKSTRIDE_STUDIO_WORKSPACE=str(account.pk),
        HTTP_X_HOOKSTRIDE_PROJECT_ENVIRONMENT="v1:" + environment,
    )
    return client, token


def url(account, project):
    return (
        f"/control/v2/testing/workspaces/{account.pk}/projects/{project.pk}/studio-draft/"
    )


def test_testing_draft_restores_exact_configuration_and_does_not_record_simulation(scope):
    account, user, member, project, destination, _ = scope
    client, token = browser(account, user)
    path = url(account, project)
    assert client.get(path).data["draft"] is None
    raw = (
        '{ "a":1, "a":2, "value":9007199254740993, '
        '"exp":1e+03, "token":"order-tag" }\n'
    )
    draft = {
        "revision": None, "mode": "destination", "target": str(destination.pk),
        "event_type": "fixture.custom", "payload_json": raw, "http_status": 503,
    }
    saved = client.put(path, draft, format="json")
    assert saved.status_code == 200
    assert saved["Cache-Control"] == "private, no-store"
    assert saved.data["environment"] == "testing"
    row = draft_models.TestingStudioDraft.objects.get(project=project, membership=member)
    assert raw not in row.ciphertext
    assert str(destination.pk) not in row.ciphertext
    token.revoke()
    assert client.get(path).status_code == 401
    fresh, _ = browser(account, user)
    restored = fresh.get(path)
    expected = {key: value for key, value in draft.items() if key != "revision"}
    assert restored.data["draft"] == expected
    assert restored.data["revision"] == saved.data["revision"]
    assert restored["Cache-Control"] == "private, no-store"
    assert not testing.TestingWorkspaceSimulation.objects.exists()
    assert not Event.objects.exists()


def test_testing_draft_scope_revision_and_modes_remain_exact(scope):
    account, user, member, project, destination, source = scope
    client, _ = browser(account, user)
    path = url(account, project)
    raw = '{"value":9007199254740993}'
    draft = {
        "revision": None, "mode": "source", "target": str(source.pk),
        "event_type": "fixture.custom", "payload_json": raw, "http_status": 400,
    }
    initial = client.put(path, draft, format="json")
    assert initial.status_code == 200
    revision = initial.data["revision"]
    production = Project.objects.create(account=account, name="Production", slug="prod")
    live = Endpoint.objects.create(project=production, name="Live", url="https://live.invalid/")
    for patch, status in (
        ({"mode": "destination", "target": str(live.pk)}, 404),
        ({"mode": "source", "target": str(destination.pk)}, 404),
        ({"payload_json": "[]"}, 400),
        ({"payload_json": '"' + "x" * 32768 + '"'}, 400),
        ({"http_status": 403}, 400),
        ({"delivery_key": "fixture"}, 400),
    ):
        response = client.put(path, {**draft, **patch, "revision": revision}, format="json")
        assert response.status_code == status
    credential = "whsec_" + "A" * 43 + "="
    rejected = client.put(path, {
        **draft, "revision": revision, "payload_json": '{"credential":"' + credential + '"}',
    }, format="json")
    assert rejected.status_code == 400
    assert rejected.data["code"] == "STUDIO_CREDENTIAL_NOT_SAVED"
    assert credential not in str(rejected.data)
    assert client.get(path).data["draft"]["payload_json"] == raw
    assert client.get(path).data["revision"] == revision
    changed = client.put(path, {
        **draft, "mode": "destination", "target": str(destination.pk),
        "revision": revision, "http_status": 429,
    }, format="json")
    assert changed.status_code == 200
    assert client.put(path, {**draft, "revision": revision}, format="json").status_code == 409
    assert client.get(path).data["draft"]["http_status"] == 429
    live_client, _ = browser(account, user, environment="production")
    assert live_client.get(path).status_code == 403
    assert live_client.get(f"/control/v2/projects/{project.pk}/studio-draft/").status_code == 404
    assert client.get(url(account, production)).status_code == 404
    assert client.get(f"/control/v2/projects/{production.pk}/studio-draft/").status_code == 403
    production_path = f"/control/v2/projects/{production.pk}/studio-draft/"
    assert live_client.get(production_path).data["draft"] is None
    second = get_user_model().objects.create_user(username="testing-draft-other")
    AccountMembership.objects.create(account=account, user=second, role="developer")
    second_client, _ = browser(account, second)
    assert second_client.get(path).data["draft"] is None
    stale_actor, _ = browser(account, second, actor=user)
    assert stale_actor.get(path).status_code == 403
    assert second_client.put(path, {
        **draft, "revision": changed.data["revision"],
    }, format="json").status_code == 409
    member.is_active = False
    member.save(update_fields=["is_active"])
    assert client.get(path).status_code == 404
    assert not draft_models.StudioDraft.objects.exists()
    project.delete()
    assert not draft_models.TestingStudioDraft.objects.exists()
