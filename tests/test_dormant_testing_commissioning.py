from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.utils import timezone

from apps.controlplane.models import AccountMembership
from apps.ingress import models as ingress_models
from apps.ingress.testing_commissioning import (
    TestingCommissioningDenied as CommissioningDenied,
)
from apps.ingress.testing_commissioning import (
    issue_testing_commissioning_intent,
    read_staged_testing_binding,
    stage_testing_commissioning_intent,
)
from apps.webhooks.models import Account, Project

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    workspace = Account.objects.create(name="Fixture", slug="testing-commissioning-fixture")
    project = Project.objects.create(account=workspace, name="Fixture", slug="fixture")
    user = get_user_model().objects.create_user(username="testing-commissioning@example.invalid")
    membership = AccountMembership.objects.create(
        account=workspace, user=user, role=AccountMembership.Role.OWNER,
    )
    binding = ingress_models.TestingCommissioningBinding.objects.create(
        project=project, deployment_id=uuid4(), version=1, policy_version=1,
        expires_at=timezone.now() + timedelta(minutes=20),
    )
    return project, user, membership, binding


def test_production_and_anonymous_denied_even_with_binding(setup):
    project, user, _, _ = setup
    for actor in (AnonymousUser(), user):
        with pytest.raises(CommissioningDenied):
            issue_testing_commissioning_intent(actor, project_id=project.pk)
    assert not ingress_models.TestingCommissioningIntent.objects.exists()
    assert not ingress_models.TestingCommissioningOutbox.objects.exists()


@pytest.fixture
def future_testing_identity(request):
    if connection.vendor != "postgresql":
        pytest.skip("rollback-only Testing identity requires PostgreSQL")
    # The enclosing pytest-django transaction rolls back this synthetic row
    # and DDL. No checked-in migration weakens the Production-only constraint.
    with connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE webhooks_project DROP CONSTRAINT wh_project_environment_production_only"
        )
    project, user, membership, binding = request.getfixturevalue("setup")
    Project.objects.filter(pk=project.pk).update(environment=Project.Environment.TESTING)
    return project, user, membership, binding


def test_canonical_attestation_stages_exactly_once(future_testing_identity):
    project, user, membership, binding = future_testing_identity
    outsider = get_user_model().objects.create_user(username="outside@example.invalid")
    with pytest.raises(CommissioningDenied):
        issue_testing_commissioning_intent(outsider, project_id=project.pk)
    intent = issue_testing_commissioning_intent(user, project_id=project.pk)
    assert intent.workspace_id == project.account_id
    assert intent.membership_id == membership.pk
    assert intent.deployment_id == binding.deployment_id
    assert timezone.now() < intent.expires_at <= timezone.now() + timedelta(minutes=5)
    assert stage_testing_commissioning_intent(intent.pk).intent_id == intent.pk
    with pytest.raises(CommissioningDenied):
        stage_testing_commissioning_intent(intent.pk)
    assert ingress_models.TestingCommissioningOutbox.objects.count() == 1


@pytest.mark.parametrize(
    "mutation", ["downgrade", "revoked", "rebound", "expired", "unknown_policy"],
)
def test_staging_revalidates_canonical_scope(future_testing_identity, mutation):
    project, user, membership, binding = future_testing_identity
    intent = issue_testing_commissioning_intent(user, project_id=project.pk)
    if mutation == "downgrade":
        membership.role = AccountMembership.Role.VIEWER
        membership.save()
    elif mutation == "revoked":
        membership.is_active = False
        membership.save()
    elif mutation == "rebound":
        ingress_models.TestingCommissioningBinding.objects.filter(pk=binding.pk).update(version=2)
    elif mutation == "expired":
        ingress_models.TestingCommissioningIntent.objects.filter(pk=intent.pk).update(expires_at=timezone.now())
    else:
        ingress_models.TestingCommissioningBinding.objects.filter(pk=binding.pk).update(policy_version=99)
        with pytest.raises(CommissioningDenied):
            issue_testing_commissioning_intent(user, project_id=project.pk)
    with pytest.raises(CommissioningDenied):
        stage_testing_commissioning_intent(intent.pk)
    assert not ingress_models.TestingCommissioningOutbox.objects.exists()
    intent.refresh_from_db()
    assert intent.staged_at is None


def test_attestation_read_requires_staged_intent_and_returns_stable_exact_evidence(
    future_testing_identity,
):
    project, user, _, binding = future_testing_identity
    intent = issue_testing_commissioning_intent(user, project_id=project.pk)
    with pytest.raises(CommissioningDenied):
        read_staged_testing_binding(intent.pk, expected_deployment_id=binding.deployment_id)
    stage_testing_commissioning_intent(intent.pk)
    with pytest.raises(CommissioningDenied):
        read_staged_testing_binding(intent.pk, expected_deployment_id=uuid4())
    evidence = read_staged_testing_binding(intent.pk, expected_deployment_id=binding.deployment_id)
    assert evidence == read_staged_testing_binding(
        intent.pk, expected_deployment_id=binding.deployment_id
    )
    assert evidence.intent_id == intent.pk
    assert evidence.project_id == project.pk
    assert evidence.workspace_id == project.account_id
    assert evidence.deployment_id == binding.deployment_id
    assert evidence.expires_at == intent.expires_at
    assert ingress_models.TestingCommissioningOutbox.objects.count() == 1


@pytest.mark.parametrize(
    "mutation", ["membership_revision", "shortened_binding", "missing_outbox", "expired"]
)
def test_attestation_read_denies_stale_staged_authority(future_testing_identity, mutation):
    project, user, membership, binding = future_testing_identity
    intent = issue_testing_commissioning_intent(user, project_id=project.pk)
    stage_testing_commissioning_intent(intent.pk)
    if mutation == "membership_revision":
        membership.role = AccountMembership.Role.ADMIN
        membership.save()
    elif mutation == "shortened_binding":
        ingress_models.TestingCommissioningBinding.objects.filter(pk=binding.pk).update(
            expires_at=timezone.now() + timedelta(seconds=30),
        )
    elif mutation == "missing_outbox":
        ingress_models.TestingCommissioningOutbox.objects.filter(intent_id=intent.pk).delete()
    else:
        ingress_models.TestingCommissioningIntent.objects.filter(pk=intent.pk).update(
            expires_at=timezone.now()
        )
    with pytest.raises(CommissioningDenied):
        read_staged_testing_binding(intent.pk, expected_deployment_id=binding.deployment_id)
