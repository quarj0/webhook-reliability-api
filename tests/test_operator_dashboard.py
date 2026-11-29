from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)
from apps.operator_dashboard import access
from apps.support.models import SupportTicket
from apps.webhooks.models import Account, Endpoint, Event, Project

URL = "/internal/operator/overview/"
ISSUER = "https://hookstride-test.cloudflareaccess.com"
AUDIENCE = "a" * 64
EMAIL = "operator@example.test"


@pytest.fixture
def access_assertion(settings, monkeypatch):
    settings.HOOKSTRIDE_OPS_ACCESS_ISSUER = ISSUER
    settings.HOOKSTRIDE_OPS_ACCESS_AUD = AUDIENCE
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {EMAIL}
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    keys = jwt.PyJWKSet.from_dict({"keys": [{**public_jwk, "kid": "access-test", "use": "sig"}]})
    monkeypatch.setattr(access, "access_keys", lambda *_: keys)

    def issue(*, key=None, **claims):
        now = timezone.now()
        return jwt.encode(
            {
                "iss": ISSUER,
                "aud": [AUDIENCE],
                "sub": "operator-test-subject",
                "type": "app",
                "email": EMAIL,
                "iat": now,
                "nbf": now,
                "exp": now + timedelta(minutes=30),
                **claims,
            },
            key or private_key,
            algorithm="RS256",
            headers={"kid": "access-test"},
        )

    return issue


@pytest.mark.django_db
def test_operator_report_rejects_customer_session_and_unsigned_forwarding(client, access_assertion):
    owner = get_user_model().objects.create_user(username="customer", email="customer@example.test")
    account = Account.objects.create(name="Customer", slug="customer")
    AccountMembership.objects.create(user=owner, account=account, role=AccountMembership.Role.OWNER)
    client.force_login(owner)
    assert client.get(URL, headers={"CF-Access-Authenticated-User-Email": EMAIL}).status_code == 403
    for token in (
        access_assertion(email=owner.email),
        access_assertion(aud=["b" * 64]),
        access_assertion(iss="https://other.cloudflareaccess.com"),
        access_assertion(type="service"),
        access_assertion(exp=timezone.now() - timedelta(seconds=10)),
        access_assertion(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    ):
        response = client.get(URL, headers={"X-Hookstride-Operator-Assertion": token})
        assert response.status_code == 403
        assert "no-store" in response.headers["Cache-Control"]


@pytest.mark.django_db
def test_operator_report_aggregates_tenants_without_serializing_private_data(
    client, settings, monkeypatch, access_assertion
):
    token = access_assertion(email=EMAIL.upper())
    now = datetime(2026, 11, 19, 12, tzinfo=UTC)
    monkeypatch.setattr("apps.operator_dashboard.views.timezone.now", lambda: now)
    user = get_user_model().objects.create_user(
        username="buyer", email="buyer@example.test", date_joined=now
    )
    internal_user = get_user_model().objects.create_user(
        username="internal", email="internal@example.test", date_joined=now
    )
    external = Account.objects.create(slug="customer", name="Private customer name")
    internal = Account.objects.create(slug="demo", name="Private demo name")
    settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = frozenset({internal.pk})
    for account, member in [(external, user), (internal, internal_user)]:
        AccountMembership.objects.create(account=account, user=member, role="owner")
        project = Project.objects.create(
            account=account, name="Private project name", slug="delivery"
        )
        endpoint = Endpoint.objects.create(
            project=project, name="Private receiver", url="https://receiver.example.test/path"
        )
        Event.objects.create(
            endpoint=endpoint,
            event_type="sample",
            payload={"private": "customer payload"},
            status=Event.Status.DELIVERED,
            attempt_count=2,
            delivered_at=now,
        )
        if account == external:
            yesterday = Event.objects.create(
                endpoint=endpoint,
                event_type="sample",
                payload={},
                status=Event.Status.FAILED,
            )
            Event.objects.filter(pk=yesterday.pk).update(created_at=now - timedelta(days=1))
            subscriptions = ProjectSubscription.objects.create(
                project=project, provider="direct", plan_code="flex", metadata={"flex_credits": 420}
            )
            charge = BillingRecord.objects.create(
                subscription=subscriptions,
                provider="direct",
                external_id="private-charge-reference",
                amount_minor=3000,
                currency="GHS",
                status="succeeded",
                occurred_at=now,
            )
            BillingRefund.objects.create(
                billing_record=charge,
                provider_refund_id="private-refund-reference",
                amount_minor=100,
                currency="GHS",
                status="processed",
                requires_review=True,
            )
        else:
            Event.objects.create(
                endpoint=endpoint,
                event_type="sample",
                payload={},
                next_attempt_at=now - timedelta(minutes=5),
            )

    SupportTicket.objects.create(
        user=user,
        account=external,
        email=user.email,
        subject="Private support subject",
        description="Private support message",
        category="technical",
        priority="urgent",
    )
    headers = {"X-Hookstride-Operator-Assertion": token}
    response = client.get(URL + "?days=7", headers=headers)
    assert response.status_code == 200
    report = response.json()
    assert report["growth"] == {
        "signups": 1,
        "new_workspaces": 1,
        "active_workspaces": 1,
        "activated_workspaces": 1,
    }
    assert report["customer_capacity"] == {
        "enabled_workspaces": 1,
        "active_projects": 1,
        "free": 0,
        "flex": 1,
        "team": 0,
        "other_or_unassigned": 0,
    }
    assert report["delivery"]["accepted"] == 2
    assert report["delivery"]["failed"] == 1
    assert report["delivery"]["recovered"] == 1
    assert report["delivery"]["queue"]["oldest_due_seconds"] == 300
    assert report["delivery"]["daily"][-2]["failed"] == 1
    assert report["billing"] == {
        "charges_minor": 3000,
        "refunds_minor": 100,
        "refunds_for_review": 1,
        "team_expiring": 0,
        "flex_remaining": 420,
    }
    assert report["support"] == {"open": 1, "urgent": 1}
    for private in (
        "customer payload",
        "Private customer",
        "Private support",
        "private-charge",
        str(external.pk),
        user.email,
        "receiver.example.test",
    ):
        assert private not in response.content.decode()
    assert client.get(URL + "?days=1", headers=headers).json()["delivery"]["accepted"] == 1
    assert client.get(URL + "?days=90", headers=headers).status_code == 400
    assert client.post(URL, headers=headers).status_code == 405


@pytest.mark.django_db
def test_operator_health_probe_authorizes_without_aggregating(client, access_assertion, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("health probe must not run report aggregation")

    monkeypatch.setattr("apps.operator_dashboard.views.snapshot", forbidden)
    url = URL + "?scope=health"
    assert client.get(url).status_code == 403
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    result = client.get(url, headers=headers)
    assert result.status_code == 200
    assert result.json() == {"authorized": True}
    assert "no-store" in result.headers["Cache-Control"]
    assert client.get(URL + "?scope=health&scope=overview", headers=headers).status_code == 400
