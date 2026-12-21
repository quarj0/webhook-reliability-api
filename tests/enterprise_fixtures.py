"""Synthetic canonical commercial agreement records for isolated acceptance tests."""

import uuid
from datetime import timedelta

from django.utils import timezone

from apps.billing.models import WorkspaceEnterpriseContract


def enterprise_contract(account, *, now=None, expires_at=None, expired=False):
    now = now or timezone.now()
    return WorkspaceEnterpriseContract.objects.create(
        workspace=account,
        reference=f"test-commercial-contract-{uuid.uuid4()}",
        valid_from=now - timedelta(days=2 if expired else 1),
        valid_until=expires_at or now + timedelta(days=-1 if expired else 1),
        approved_at=now - timedelta(days=2),
    )
