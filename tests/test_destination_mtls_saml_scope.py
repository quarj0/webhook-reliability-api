"""Regression of the post-authentication SAML binding revocation boundary."""

import base64
from datetime import timedelta
from threading import Event, Thread
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.access import get_project_membership
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.security.models import WorkspaceSAMLBinding, WorkspaceSAMLConfiguration
from apps.security.saml_identity import subject_digest
from apps.security.saml_login import _issue_scoped_token
from apps.webhooks.models import Account, Endpoint, Project
from tests.enterprise_fixtures import enterprise_contract
from tests.test_destination_mtls_preparation import identity


@pytest.mark.django_db(transaction=True)
@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode())
def test_real_saml_binding_revocation_after_authentication_denies_mtls_delete():
    if connection.vendor != "postgresql":
        pytest.skip("Requires independent PostgreSQL transactions to verify committed revocation.")
    user = get_user_model().objects.create_user(username="mtls-saml-race")
    account = Account.objects.create(name="SAML workspace", slug="mtls-saml")
    project = Project.objects.create(account=account, name="Project", slug="mtls-saml")
    endpoint = Endpoint.objects.create(
        project=project,
        name="Receiver",
        url="https://receiver.example.com/webhook",
    )
    member = AccountMembership.objects.create(
        account=account,
        user=user,
        role=AccountMembership.Role.ADMIN,
    )
    now = timezone.now()
    UserMFA.objects.create(user=user, encrypted_secret="fixture", confirmed_at=now)
    config = WorkspaceSAMLConfiguration.objects.create(
        account=account,
        enterprise_contract=enterprise_contract(account, now=now),
        certificate_expires_at=now + timedelta(days=1),
    )
    binding = WorkspaceSAMLBinding.objects.create(
        membership=member,
        configuration=config,
        subject_digest=subject_digest("fixture-subject"),
        configuration_revision=config.revision,
        trust_updated_at=config.updated_at,
        membership_updated_at=member.updated_at,
    )
    raw = _issue_scoped_token(binding, None)["token"]
    ProjectMTLSEntitlement.objects.create(
        project=project,
        account=account,
        environment="production",
        expires_at=now + timedelta(hours=1),
    )
    url = f"/control/v2/projects/{project.pk}/destinations/{endpoint.pk}/mtls/"
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    prepared = client.put(url, identity(), format="json", secure=True)
    assert prepared.status_code == 200, prepared.data
    previous = EndpointMTLSCredential.objects.get(endpoint=endpoint)
    entered, resume = Event(), Event()
    outcomes = []

    def after_authentication(*args, **kwargs):
        # The view has already accepted the real SAML credential and called
        # authentication. Before it locks the membership, commit revocation
        # using the independent owner transaction.
        entered.set()
        if not resume.wait(8):
            raise RuntimeError("Fixture timeout")
        return get_project_membership(*args, **kwargs)

    def delete_in_thread():
        close_old_connections()
        try:
            c = APIClient()
            c.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
            response = c.delete(url, secure=True)
            outcomes.append(response.status_code)
        finally:
            close_old_connections()

    with patch("apps.destinations.mtls_api.get_project_membership", after_authentication):
        thread = Thread(target=delete_in_thread)
        thread.start()
        try:
            assert entered.wait(8)
            WorkspaceSAMLBinding.objects.filter(pk=binding.pk).delete()
            # The regular ControlToken remains valid absent its scoped proof.
            prefix = raw.split("_")[1]
            assert ControlToken.objects.get(prefix=prefix).is_usable()
        finally:
            resume.set()
            thread.join(timeout=8)
    assert not thread.is_alive()
    assert outcomes == [403]
    previous.refresh_from_db()
    assert previous.revoked_at is None
    assert previous.credential_ciphertext
