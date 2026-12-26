"""Source-default forwarding and unbounded plan count on real PostgreSQL."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project


@pytest.mark.django_db(transaction=True)
def test_concurrent_source_default_connections_are_distinct(settings):
    if connection.vendor != "postgresql":
        pytest.skip("Requires actual PostgreSQL row locks")
    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"k" * 32).decode()
    settings.HOOKSTRIDE_FREE_ACTIVE_SOURCE_LIMIT = 1
    settings.HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT = 0
    account = Account.objects.create(name="Concurrent sources", slug="concurrent-sources")
    user = get_user_model().objects.create_user(
        username="concurrent-owner@example.invalid", email="concurrent-owner@example.invalid",
    )
    AccountMembership.objects.create(account=account, user=user, role="owner")
    UserMFA.objects.create(user=user, encrypted_secret="test-only", confirmed_at=timezone.now())
    project = Project.objects.create(account=account, slug="production", name="Production")
    ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="free", status="active",
    )
    destination = Endpoint.objects.create(
        project=project, name="Shared destination", url="https://receiver.invalid",
    )
    _, raw = ControlToken.issue(
        user=user, name="Source concurrency", expires_at=timezone.now() + timedelta(hours=1),
        mfa_verified=True,
    )
    path = f"/control/v1/projects/{project.pk}/incoming/sources/"
    barrier = Barrier(8, timeout=20)

    def create(index):
        close_old_connections()
        try:
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
            barrier.wait()
            response = client.post(path, {
                "name": f"Independent account {index}", "provider": "custom", "routing": "rules",
                "default_destination": str(destination.pk),
            }, format="json")
            assert response.status_code == 201, response.data
            return response.data["id"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(create, range(8)))
    assert len(set(ids)) == 8
    assert IncomingSource.objects.filter(project=project, is_active=True).count() == 8
    assert EventRoute.objects.filter(source__project=project, endpoint=destination,
                                     is_source_default=True, is_active=True).count() == 8
