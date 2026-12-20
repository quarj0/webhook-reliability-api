from base64 import urlsafe_b64encode
from dataclasses import asdict
from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone

from apps.controlplane.models import AccountMembership
from apps.ingress.models import IncomingSource
from apps.ingress.models import TestingCommissioningBinding as CommissioningBinding
from apps.ingress.testing_commissioning import TestingCommissioningDenied as Denied
from apps.ingress.testing_source_inventory import (
    TestingSourceRevisionConflict as RevisionConflict,
)
from apps.ingress.testing_source_inventory import (
    read_testing_source_inventory,
    rename_testing_source,
)
from apps.webhooks.models import Account, Project

pytestmark = pytest.mark.django_db



@pytest.fixture
def future_testing_identity():
    if connection.vendor != "postgresql":
        pytest.skip("Rollback-only Testing identity requires PostgreSQL.")
    # Pytest owns this rollback. Never change the checked-in database fence
    # or import test modules as plugins during collection.
    with connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE webhooks_project DROP CONSTRAINT wh_project_environment_production_only"
        )
    workspace = Account.objects.create(name="Fixture", slug="testing-inventory-fixture")
    project = Project.objects.create(
        account=workspace, name="Testing fixture", slug="testing-fixture",
        environment=Project.Environment.TESTING,
    )
    actor = get_user_model().objects.create_user(username="testing-inventory@example.invalid")
    membership = AccountMembership.objects.create(
        account=workspace, user=actor, role=AccountMembership.Role.OWNER,
    )
    binding = CommissioningBinding.objects.create(
        project=project, deployment_id=uuid4(), version=1, policy_version=1,
        expires_at=timezone.now() + timedelta(minutes=20),
    )
    return project, actor, membership, binding


def test_scoped_testing_source_state_survives_reload_without_production_fallback(
    future_testing_identity, settings,
):
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = urlsafe_b64encode(bytes(32)).decode("ascii")
    project, actor, membership, binding = future_testing_identity
    prod = Project.objects.create(account_id=project.account_id, name="Production", slug="other")
    text = "same display name"
    testing = IncomingSource.objects.create(
        project_id=project.pk, name=text, provider="custom",
        signing_secret="fixture-testing-secret",
    )
    production = IncomingSource.objects.create(
        project=prod, name=text, provider="custom", signing_secret="fixture-production-secret",
    )
    options = {"project_id": project.pk, "expected_deployment_id": binding.deployment_id}
    original = read_testing_source_inventory(actor, **options)
    assert original.environment == "testing"
    assert original.project_id == project.pk
    assert [row.id for row in original.sources] == [testing.pk]
    assert set(asdict(original.sources[0])) == {"id", "name", "provider", "is_active", "updated_at"}

    params = {"expected_updated_at": original.sources[0].updated_at, "name": "Saved Testing label"}
    with pytest.raises(Denied):
        rename_testing_source(actor, source_id=production.pk, **options, **params)
    with pytest.raises(Denied):
        read_testing_source_inventory(actor, **{**options, "expected_deployment_id": uuid4()})
    saved = rename_testing_source(actor, source_id=testing.pk, **options, **params)
    with pytest.raises(Denied):
        read_testing_source_inventory(actor, **{**options, "project_id": prod.pk})
    assert read_testing_source_inventory(actor, **options).sources == (saved,)
    with pytest.raises(RevisionConflict):
        rename_testing_source(actor, source_id=testing.pk, **options, **params)

    testing.refresh_from_db()
    production.refresh_from_db()
    assert testing.name == saved.name and production.name == text
    assert testing.get_signing_secret() == "fixture-testing-secret"
    assert production.get_signing_secret() == "fixture-production-secret"
    membership.is_active = False
    membership.save(update_fields=["is_active"])
    with pytest.raises(Denied):
        read_testing_source_inventory(actor, **options)


def test_production_fence_stays_installed_outside_fixture():
    if connection.vendor != "postgresql":
        pytest.skip("Production project fence assertion requires PostgreSQL")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM pg_constraint WHERE conname='wh_project_environment_production_only'"
        )
        assert cursor.fetchone() == (1,)
