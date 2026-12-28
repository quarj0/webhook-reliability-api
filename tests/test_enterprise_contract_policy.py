"""Canonical commercial Enterprise feature scope and lifecycle, never a pilot whitelist."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.billing.enterprise_contracts import (
    active_enterprise_contract,
    enterprise_feature_available,
)
from apps.billing.models import WorkspaceEnterpriseContract
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.webhooks.models import Account
from tests.enterprise_fixtures import enterprise_contract

pytestmark = pytest.mark.django_db


def test_all_approved_active_enterprise_workspaces_receive_same_features():
    first = Account.objects.create(name="First", slug="enterprise-first")
    second = Account.objects.create(name="Second", slug="enterprise-second")
    free = Account.objects.create(name="Free", slug="enterprise-free")
    expired = Account.objects.create(name="Expired", slug="enterprise-expired")
    enterprise_contract(first)
    enterprise_contract(second)
    enterprise_contract(expired, expired=True)
    for account in [first, second]:
        assert active_enterprise_contract(account.id)
        assert enterprise_feature_available(account.id, "saml_sso")
        assert enterprise_feature_available(account.id, "mtls")
        assert not enterprise_feature_available(account.id, "undefined_negotiated_feature")
        # A feature agreement is not an invented quota or prepaid allocation.
        assert effective_resource_plan(account.id) == "free"
    for account in [free, expired]:
        assert active_enterprise_contract(account.id) is None
        assert not enterprise_feature_available(account.id, "saml_sso")
        assert not enterprise_feature_available(account.id, "mtls")
    Account.objects.filter(pk=first.pk).update(is_active=False)
    assert not enterprise_feature_available(first.id, "saml_sso")


def test_commercial_reference_unique_and_revocation_exact_workspace():
    first = Account.objects.create(name="First", slug="contract-first")
    second = Account.objects.create(name="Second", slug="contract-second")
    initial = enterprise_contract(first)
    other = enterprise_contract(second)
    now = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkspaceEnterpriseContract.objects.create(
            workspace=second,
            reference=initial.reference,
            valid_from=now,
            valid_until=now + timedelta(days=3),
            status=WorkspaceEnterpriseContract.Status.SUPERSEDED,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        enterprise_contract(first)
    with pytest.raises(CommandError):
        call_command("record_enterprise_contract", second.pk, revoke_reference=initial.reference)
    assert active_enterprise_contract(first.pk).pk == initial.pk
    assert active_enterprise_contract(second.pk).pk == other.pk
    call_command("record_enterprise_contract", first.pk, revoke_reference=initial.reference)
    assert not active_enterprise_contract(first.pk)
    assert active_enterprise_contract(second.pk).pk == other.pk
