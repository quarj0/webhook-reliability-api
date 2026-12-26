import uuid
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
    # Fixture database rollbacks can reuse a staff PK while the shared
    # throttle cache keeps that principal's counters from a prior test.
    # Keep the real limit/backend and share counters within each test only.
    settings.CACHES = {
        **settings.CACHES,
        "default": {**settings.CACHES["default"], "KEY_PREFIX": f"ops-test-{uuid.uuid4().hex}"},
    }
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
def test_operator_health_probe_authorizes_without_aggregating(
    client, access_assertion, monkeypatch
):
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


@pytest.mark.django_db
def test_ops_desk_requires_verified_unique_active_staff(client, access_assertion):
    url = "/internal/operator/tickets/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    assert client.get(url).status_code == 403
    assert client.get(url, headers=headers).status_code == 403
    user = get_user_model().objects.create_user(username="operator", email=EMAIL)
    assert client.get(url, headers=headers).status_code == 403
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    assert client.get(url, headers=headers).status_code == 200
    assert "no-store" in client.get(url, headers=headers).headers["Cache-Control"]
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert client.get(url, headers=headers).status_code == 403


@pytest.mark.django_db
def test_ops_ticket_claim_reply_version_and_audit(client, access_assertion):
    from django.contrib.admin.models import LogEntry

    operator = get_user_model().objects.create_user(username="operator", email=EMAIL, is_staff=True)
    ticket = SupportTicket.objects.create(
        email="customer@example.test", subject="Delivery issue",
        description="Please investigate.", category="technical",
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    url = f"/internal/operator/tickets/{ticket.pk}/"
    detail = client.get(url, headers=headers).json()
    assert detail["assigned_to"] is None
    payload = {"version": detail["updated_at"], "assignment": "claim",
               "priority": "urgent", "status": "in_progress",
               "note": "We are investigating.", "reply": True}
    response = client.post(url, payload, content_type="application/json", headers=headers)
    assert response.status_code == 200
    ticket.refresh_from_db()
    assert ticket.assigned_to_id == operator.pk
    assert ticket.status == "in_progress"
    assert ticket.priority == "urgent"
    assert ticket.notes.get().author_id == operator.pk
    assert ticket.notifications.count() == 2
    assert client.post(url, payload, content_type="application/json",
        headers=headers).status_code == 409
    assert ticket.notifications.count() == 2
    assert ticket.notes.count() == 1
    mine = client.get("/internal/operator/tickets/?assignment=mine", headers=headers).json()
    assert mine["tickets"][0]["id"] == str(ticket.pk)
    unassigned = client.get(
        "/internal/operator/tickets/?assignment=unassigned", headers=headers
    ).json()
    assert not unassigned["tickets"]
    audit = LogEntry.objects.get(change_message__startswith="ops:ticket.update")
    assert audit.user_id == operator.pk
    assert "We are investigating" not in audit.change_message
    assert "We are investigating" not in client.get(
        "/internal/operator/audit/", headers=headers
    ).content.decode()


@pytest.mark.django_db
def test_ops_customer_project_delivery_and_billing_are_scoped_and_redacted(
    client, access_assertion
):
    from apps.webhooks.models import DeliveryAttempt

    get_user_model().objects.create_user(username="operator", email=EMAIL, is_staff=True)
    user = get_user_model().objects.create_user(username="customer", email="buyer@example.test")
    account = Account.objects.create(name="Customer workspace", slug="customer")
    other = Account.objects.create(name="Other workspace", slug="other")
    AccountMembership.objects.create(user=user, account=account, role="owner")
    project = Project.objects.create(account=account, name="Project", slug="project")
    wrong = Project.objects.create(account=other, name="Other project", slug="other")
    endpoint = Endpoint.objects.create(project=project, name="Receiver",
        url="https://private.example.test/path")
    event = Event.objects.create(endpoint=endpoint, event_type="test", payload={
        "secret": "private payload"},
                                 status=Event.Status.FAILED, attempt_count=1)
    DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=500,
                                   request_body="private payload", request_headers={
                                       "Authorization": "private token"},
                                   response_body="private response", error="private raw error")
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    found = client.get(
        "/internal/operator/customers/?q=buyer%40example.test", headers=headers
    ).json()
    assert [a["id"] for a in found["customers"]] == [str(account.pk)]
    detail = client.get(f"/internal/operator/customers/{account.pk}/", headers=headers).json()
    assert [p["id"] for p in detail["projects"]] == [str(project.pk)]
    project_detail = client.get(f"/internal/operator/projects/{project.pk}/", headers=headers)
    assert project_detail.status_code == 200
    assert project_detail.json()["events"][0]["id"] == str(event.pk)
    url = f"/internal/operator/projects/{project.pk}/events/{event.pk}/"
    response = client.get(url, headers=headers)
    assert response.status_code == 200
    assert response.json()["attempts"][0]["status_code"] == 500
    for secret in ("private payload", "private token", "private response", "private raw error",
        "private.example.test"):
        assert secret not in response.content.decode()
        assert secret not in project_detail.content.decode()
    assert client.get(f"/internal/operator/projects/{wrong.pk}/events/{event.pk}/",
        headers=headers).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_customer_and_operator_ticket_updates_commit_once(access_assertion, monkeypatch):
    """Real row-lock contention; run only against an isolated PostgreSQL test DB."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection
    from django.test import Client

    from apps.controlplane.models import ControlToken

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for actual row-lock contention")

    monkeypatch.setattr("apps.support.human.enqueue_notifications", lambda: None)
    monkeypatch.setattr("apps.operator_dashboard.desk.enqueue_notifications", lambda: None)
    customer = get_user_model().objects.create_user(username="race-customer",
        email="customer@example.test")
    get_user_model().objects.create_user(username="race-operator", email=EMAIL, is_staff=True)
    _, token = ControlToken.issue(
        user=customer, name="race", expires_at=timezone.now() + timedelta(hours=1)
    )
    assertion = access_assertion()
    ticket = SupportTicket.objects.create(
        user=customer, in_app=True, subject="Concurrent issue", category="technical",
        email=customer.email, description="Investigate concurrent replies.",
    )
    version = ticket.updated_at.isoformat()
    contenders = 16
    barrier = Barrier(contenders, timeout=20)

    def attempt(index):
        close_old_connections()
        try:
            browser = Client()
            barrier.wait()
            if index % 2:
                response = browser.post(
                    f"/internal/operator/tickets/{ticket.pk}/",
                    {"version": version, "note": f"Staff reply {index}", "reply": True},
                    content_type="application/json",
                    headers={"X-Hookstride-Operator-Assertion": assertion},
                )
            else:
                response = browser.post(
                    f"/control/v1/support/human/{ticket.pk}/",
                    {"version": version, "message": f"Customer reply {index}"},
                    content_type="application/json",
                    headers={"Authorization": "Bearer " + token},
                )
            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=contenders) as pool:
        results = list(pool.map(attempt, range(contenders)))
    assert sum(code in (200, 201) for code in results) == 1, results
    assert results.count(409) == contenders - 1, results
    assert ticket.notes.count() == 1
    assert ticket.notifications.count() <= 1



@pytest.mark.django_db
def test_ops_transfer_eligibility_and_stale_version(client, access_assertion, settings):
    from django.contrib.admin.models import LogEntry

    owner = get_user_model().objects.create_user(username="owner-staff", email=EMAIL, is_staff=True)
    target = get_user_model().objects.create_user(
        username="other-staff", email="other@example.test", is_staff=True
    )
    inactive = get_user_model().objects.create_user(
        username="inactive-staff", email="inactive@example.test", is_staff=True, is_active=False
    )
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {EMAIL, target.email, inactive.email}
    ticket = SupportTicket.objects.create(
        assigned_to=owner, subject="Transfer", description="Review request",
        category="technical", email="customer@example.test",
    )
    url = f"/internal/operator/tickets/{ticket.pk}/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    other_headers = {"X-Hookstride-Operator-Assertion": access_assertion(email=target.email)}
    detail = client.get(url, headers=headers).json()
    assert {row["id"] for row in detail["operators"]} == {str(owner.pk), str(target.pk)}

    def transfer(auth, pk):
        return client.post(
            url, {"assignment": "transfer", "assignee_id": pk, "version": detail["updated_at"]},
            content_type="application/json", headers=auth,
        )

    assert transfer(other_headers, owner.pk).status_code == 403
    assert transfer(headers, inactive.pk).status_code == 400
    assert transfer(headers, target.pk).status_code == 200
    assert transfer(headers, target.pk).status_code == 409
    ticket.refresh_from_db()
    assert ticket.assigned_to_id == target.pk
    assert LogEntry.objects.filter(
        change_message=f"ops:ticket.transfer:{owner.pk}:{target.pk}"
    ).count() == 1


@pytest.mark.django_db
def test_staff_paths_reject_second_active_handover(client, access_assertion):
    from apps.controlplane.models import ControlToken
    from apps.support.models import SupportConversation

    staff = get_user_model().objects.create_user(username="staff", email=EMAIL, is_staff=True)
    _, token = ControlToken.issue(
        user=staff, name="Legacy staff", expires_at=timezone.now() + timedelta(hours=1)
    )
    customer = get_user_model().objects.create_user(username="handover-customer")
    chat = SupportConversation.objects.create(user=customer)
    common = {
        "user": customer, "conversation": chat, "in_app": True,
        "email": "customer@example.test", "subject": "Support", "description": "Review",
        "category": "technical",
    }
    old = SupportTicket.objects.create(**common, status="resolved")
    active = SupportTicket.objects.create(**common)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    ops_url = f"/internal/operator/tickets/{old.pk}/"
    legacy_url = f"/control/v1/support/admin/tickets/{old.pk}/"
    assert client.post(
        ops_url, {"version": old.updated_at.isoformat(), "status": "open"},
        headers=headers, content_type="application/json",
    ).status_code == 409
    assert client.post(
        legacy_url, {"status": "in_progress"}, headers={"Authorization": "Bearer " + token},
        content_type="application/json",
    ).status_code == 409
    old.refresh_from_db()
    assert old.status == "resolved"
    assert old.notifications.count() == 0
    active.status = "closed"
    active.save(update_fields=["status"])
    assert client.post(
        ops_url, {"version": old.updated_at.isoformat(), "status": "open"},
        headers=headers, content_type="application/json",
    ).status_code == 200


@pytest.mark.django_db
def test_support_report_counts_only_real_public_replies_and_known_resolution(
    client, access_assertion, settings
):
    from apps.support.models import SupportTicketNote

    staff = get_user_model().objects.create_user(
        username="report-staff", email=EMAIL, is_staff=True
    )
    settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = frozenset()
    now = timezone.now()
    common = {"subject": "Support", "description": "Review",
              "category": "technical", "email": "customer@example.test"}
    ticket = SupportTicket.objects.create(
        **common, status="resolved", satisfaction=5, resolution_at=now - timedelta(minutes=10)
    )
    pending = SupportTicket.objects.create(**common)
    SupportTicket.objects.create(**common, status="closed")
    SupportTicket.objects.filter(pk=ticket.pk).update(created_at=now - timedelta(minutes=40))
    reply = SupportTicketNote.objects.create(
        ticket=ticket, author=staff, content="Public reply", is_public=True
    )
    SupportTicketNote.objects.filter(pk=reply.pk).update(created_at=now - timedelta(minutes=35))
    SupportTicketNote.objects.create(ticket=pending, author=staff, content="Internal only")
    SupportTicketNote.objects.create(
        ticket=pending, author=staff, content="Customer text", is_public=True, is_customer=True
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    url = "/internal/operator/support-reports/"
    assert client.get(url).status_code == 403
    assert client.get(url + "?days=365", headers=headers).status_code == 400
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.content
    data = response.json()
    assert (data["opened"], data["outstanding"], data["resolved"]) == (3, 1, 2)
    assert data["responded"] == 1
    assert data["avg_response"] == 300
    assert data["timed_resolutions"] == 1
    assert data["avg_resolution"] == 1800
    assert data["rated"] == 1
    assert data["satisfaction"] == 5


@pytest.mark.django_db
def test_go_delivery_bridge_never_exposes_payload_or_cross_project_lookup(
    client, access_assertion, monkeypatch
):
    from types import SimpleNamespace
    from uuid import uuid4

    from apps.operator_dashboard import go_diagnostics

    get_user_model().objects.create_user(username="go-staff", email=EMAIL, is_staff=True)
    account = Account.objects.create(name="Go", slug="go-test")
    project = Project.objects.create(account=account, name="Go", slug="go")
    other = Project.objects.create(account=account, name="Other", slug="other")
    event_id = uuid4()
    event = {
        "id": str(event_id), "status": "failed", "attempt_count": 1,
        "created_at": timezone.now().isoformat(), "payload": {"secret": "sensitive payload"},
        "attempts": [{"attempt_number": 1, "status_code": 500, "duration_ms": 10,
                      "error": "sensitive upstream response", "request_body": "sensitive body"}],
    }

    def lookup(selected, identity):
        assert selected.pk == project.pk
        assert identity == event_id
        return event

    reader = SimpleNamespace(
        event_detail=lookup, event_page=lambda req, selected, size: {"results": [event]},
    )
    monkeypatch.setattr(
        go_diagnostics, "reader_for", lambda selected: reader if selected.pk == project.pk else None
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    result = client.get(f"/internal/operator/projects/{project.pk}/", headers=headers)
    assert result.status_code == 200, result.content
    assert result.json()["data_source"] == "go"
    url = f"/internal/operator/projects/{project.pk}/events/{event_id}/"
    response = client.get(url, headers=headers)
    assert response.status_code == 200
    assert response.json()["attempts"][0]["status_code"] == 500
    assert "sensitive" not in response.content.decode()
    assert "sensitive" not in result.content.decode()
    assert client.get(
        f"/internal/operator/projects/{other.pk}/events/{event_id}/", headers=headers
    ).status_code == 404
    event["id"] = str(uuid4())
    assert client.get(url, headers=headers).status_code == 503


@pytest.mark.django_db
def test_announcement_publish_retry_withdraw_and_customer_permissions(client, access_assertion):
    from uuid import uuid4

    from django.contrib.admin.models import LogEntry

    from apps.controlplane.models import ControlToken
    from apps.support.models import SupportAnnouncement

    staff = get_user_model().objects.create_user(
        username="notice-staff", email=EMAIL, is_staff=True
    )
    customer = get_user_model().objects.create_user(username="notice-customer")
    _, token = ControlToken.issue(
        user=customer, name="Customer", expires_at=timezone.now() + timedelta(hours=1)
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    customer_headers = {"Authorization": "Bearer " + token}
    ops_url = "/internal/operator/announcements/"
    url = "/control/v1/support/announcements/"
    payload = {"action": "publish", "announcement_id": str(uuid4()), "title": "New feature",
               "message": "New account settings are available.", "duration_days": 7}

    def publish():
        return client.post(ops_url, payload, headers=headers, content_type="application/json")

    assert client.get(url).status_code in (401, 403)
    assert publish().status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    assert publish().status_code == 200
    assert publish().status_code == 200
    assert SupportAnnouncement.objects.count() == 1
    assert LogEntry.objects.filter(change_message="ops:announcement.publish").count() == 1
    result = client.get(url, headers=customer_headers)
    assert result.status_code == 200
    assert result.json()["announcements"][0]["title"] == payload["title"]
    assert "published_by" not in result.content.decode()
    payload["message"] = "Different content"
    assert publish().status_code == 409
    withdraw = {"action": "withdraw", "announcement_id": payload["announcement_id"]}
    for _ in range(2):
        assert client.post(
            ops_url, withdraw, headers=headers, content_type="application/json"
        ).status_code == 200
    assert client.get(url, headers=customer_headers).json()["announcements"] == []
    assert LogEntry.objects.filter(change_message="ops:announcement.withdraw").count() == 1


@pytest.mark.django_db
def test_recovery_triage_never_changes_credentials(client, access_assertion):
    from apps.controlplane.models import ControlToken

    staff = get_user_model().objects.create_user(username="recovery", email=EMAIL, is_staff=True)
    customer = get_user_model().objects.create_user(username="locked-customer")
    control, _ = ControlToken.issue(
        user=customer, name="Existing token", expires_at=timezone.now() + timedelta(hours=1)
    )
    ticket = SupportTicket.objects.create(
        user=customer, assigned_to=staff, category="account", email="customer@example.test",
        subject="Lost authenticator", description="Request account recovery",
    )
    url = f"/internal/operator/tickets/{ticket.pk}/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    payload = {"version": ticket.updated_at.isoformat(), "recovery_state": "awaiting_evidence",
               "note": "Independent ownership evidence requested."}
    assert client.post(
        url, payload, headers=headers, content_type="application/json"
    ).status_code == 200
    ticket.refresh_from_db()
    payload["version"] = ticket.updated_at.isoformat()
    payload["recovery_state"] = "review_required"
    assert client.post(
        url, payload, headers=headers, content_type="application/json"
    ).status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    assert client.post(
        url, payload, headers=headers, content_type="application/json"
    ).status_code == 200
    ticket.refresh_from_db()
    control.refresh_from_db()
    assert ticket.recovery_state == "review_required"
    SupportTicket.objects.create(
        category="technical", email="customer@example.test", subject="Other ticket",
        description="Not a recovery request",
    )
    queue = "/internal/operator/tickets/?recovery="
    for state, expected in (("review_required", [str(ticket.pk)]), ("not_started", [])):
        response = client.get(queue + state, headers=headers)
        assert response.status_code == 200
        assert [row["id"] for row in response.json()["tickets"]] == expected
    assert client.get(queue + "approved", headers=headers).status_code == 400
    assert control.is_active
    assert ticket.notes.filter(is_public=True).count() == 0
    assert ticket.notifications.count() == 0



@pytest.mark.django_db(transaction=True)
def test_concurrent_staff_reopen_same_chat_only_one_wins(access_assertion, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection
    from django.test import Client

    from apps.support.models import SupportConversation

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for actual row-lock contention")

    monkeypatch.setattr("apps.operator_dashboard.desk.enqueue_notifications", lambda: None)
    get_user_model().objects.create_user(username="race-staff", email=EMAIL, is_staff=True)
    customer = get_user_model().objects.create_user(username="race-chat-customer")
    token = access_assertion()
    for _ in range(20):
        chat = SupportConversation.objects.create(user=customer)
        tickets = [
            SupportTicket.objects.create(
                user=customer, conversation=chat, in_app=True, status="resolved",
                email="customer@example.test", subject="Same conversation",
                description="Retry", category="technical",
            )
            for _ in range(2)
        ]
        barrier = Barrier(2, timeout=15)

        def reopen(ticket, barrier=barrier):
            close_old_connections()
            try:
                barrier.wait()
                return Client().post(
                    f"/internal/operator/tickets/{ticket.pk}/",
                    {"version": ticket.updated_at.isoformat(), "status": "open"},
                    content_type="application/json",
                    headers={"X-Hookstride-Operator-Assertion": token},
                ).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reopen, tickets))
        assert sorted(results) == [200, 409]
        assert SupportTicket.objects.filter(conversation=chat, status="open").count() == 1



@pytest.mark.django_db
def test_historical_credentials_redacted_from_all_support_reads(client, access_assertion):
    from apps.controlplane.models import ControlToken
    from apps.support.api import conversation_token
    from apps.support.models import SupportConversation, SupportMessage, SupportTicketNote

    staff = get_user_model().objects.create_user(username="redaction-staff", email=EMAIL,
                                                 is_staff=True)
    customer = get_user_model().objects.create_user(username="redaction-customer")
    chat = SupportConversation.objects.create(user=customer)
    samples = [
        "whrctl_" + "a" * 24,
        "whrr_" + "a" * 16 + "_" + "-" + "b" * 42,
        "password: historical-secret",
        "otp: 123456",
        "password: short",
        "Cookie: sessionid=historical-cookie",
        "Authorization: Basic dGVzdDp0ZXN0",
        "https://test:historical-url-password@example.test",
        "pass%77ord%3A%20encoded-secret",
        "pass%2577ord%253A%2520encoded-secret",
        "pass%2\u200b577ord%253A%2520encoded-secret",
        "pass\u200bword: disguised-secret",
        "-----BEGIN PRIVATE KEY-----",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.signature",
    ]
    for index, sample in enumerate(samples):
        SupportMessage.objects.create(
            conversation=chat, role="user" if index % 2 == 0 else "assistant", content=sample,
        )
    SupportMessage.objects.create(
        conversation=chat, role="user", content="Delivery failed with HTTP 500."
    )
    ticket = SupportTicket.objects.create(
        user=customer, conversation=chat, in_app=True, category="technical",
        email="customer@example.test", subject=samples[1], description=samples[2],
    )
    SupportTicketNote.objects.create(
        ticket=ticket, author=staff, content=samples[4], is_public=True
    )
    SupportTicketNote.objects.create(
        ticket=ticket, author=staff, content=samples[5], is_public=False
    )
    _, staff_token = ControlToken.issue(
        user=staff, name="Staff", expires_at=timezone.now() + timedelta(hours=1)
    )
    _, customer_token = ControlToken.issue(
        user=customer, name="Customer", expires_at=timezone.now() + timedelta(hours=1)
    )
    ops = {"X-Hookstride-Operator-Assertion": access_assertion()}
    legacy = {"Authorization": "Bearer " + staff_token}
    auth = {"Authorization": "Bearer " + customer_token}
    reads = [
        (f"/internal/operator/tickets/{ticket.pk}/", ops),
        ("/internal/operator/tickets/", ops),
        (f"/control/v1/support/admin/tickets/{ticket.pk}/", legacy),
        ("/control/v1/support/admin/tickets/", legacy),
        (f"/control/v1/support/human/{ticket.pk}/", auth),
        ("/control/v1/support/human/", auth),
        ("/control/v1/support/ai/?conversation=" + conversation_token(chat), auth),
        ("/control/v1/support/ai/?history=1", auth),
    ]
    for url, headers in reads:
        response = client.get(url, headers=headers)
        assert response.status_code == 200, (url, response.status_code)
        body = response.content.decode()
        for sample in samples:
            assert sample not in body, url
        assert "historical-secret" not in body
        assert "historical-cookie" not in body
        assert "encoded-secret" not in body
    response = client.get(reads[0][0], headers=ops).json()
    assert response["conversation"][-1]["content"] == "Delivery failed with HTTP 500."
    assert all(
        item["content"] == "[Redacted: credential material]"
        for item in response["conversation"][:-1]
    )
    assert chat.messages.count() == len(samples) + 1



@pytest.mark.django_db
def test_announcement_publish_rejects_registration_credentials(client, access_assertion):
    from urllib.parse import quote
    from uuid import uuid4

    from django.contrib.admin.models import LogEntry

    from apps.controlplane.models import ControlToken
    from apps.support.models import SupportAnnouncement

    staff = get_user_model().objects.create_user(
        username="registration-notice-staff", email=EMAIL, is_staff=True, is_superuser=True,
    )
    customer = get_user_model().objects.create_user(username="registration-notice-customer")
    _, token = ControlToken.issue(
        user=customer, name="Customer", expires_at=timezone.now() + timedelta(hours=1)
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    auth = {"Authorization": "Bearer " + token}
    url = "/internal/operator/announcements/"
    # Same format as ReferenceRegistrationKey.issue(), not a live credential.
    raw = "whrr_" + "a" * 16 + "_" + "-" + "b" * 42
    samples = [
        raw, raw.upper(), raw.replace("whrr", "wh%72r"),
        quote(raw.replace("whrr", "wh%72r"), safe=""),
        raw.replace("whrr", "wh\u200brr"),
    ]
    for sample in samples:
        for field in ("title", "message"):
            data = {
                "action": "publish", "announcement_id": str(uuid4()),
                "title": "Product notice", "message": "A feature is available.",
                "duration_days": 7, field: sample,
            }
            response = client.post(url, data, headers=headers, content_type="application/json")
            assert response.status_code == 400
            assert sample not in response.content.decode()
    assert SupportAnnouncement.objects.count() == 0
    assert not LogEntry.objects.filter(change_message="ops:announcement.publish").exists()
    # Directly seed an old record to exercise the read boundary independently.
    now = timezone.now()
    old = SupportAnnouncement.objects.create(
        title=raw, message=raw, published_by=staff, published_at=now,
        expires_at=now + timedelta(days=1),
    )
    for path, credentials in (
        (url, headers), ("/control/v1/support/announcements/", auth),
    ):
        response = client.get(path, headers=credentials)
        assert response.status_code == 200
        row = response.json()["announcements"][0]
        assert row["title"] == row["message"] == "[Redacted: credential material]"
        assert raw not in response.content.decode()
    response = client.post(
        url, {"action": "withdraw", "announcement_id": str(old.pk)},
        headers=headers, content_type="application/json",
    )
    assert response.status_code == 200
    assert raw not in response.content.decode()



@pytest.mark.parametrize("sample", [
    '{"Authorization": "Basic Zml4dHVyZTpmaXh0dXJl"}',
    '{"Cookie": "sessionid=synthetic-session"}',
    '{"Proxy-Authorization": "Digest synthetic-credential"}',
    '{"Set-Cookie": "sessionid=synthetic-session; Secure"}',
    "{'authorization': 'Basic fixture'}",
    r'{\"Cookie\": \"sessionid=synthetic-session\"}',
    "Authorization: Basic fixture",
    "Cookie: sessionid=synthetic-session",
    "%22Authorization%22%3A%20%22Basic%20fixture%22",
])
@pytest.mark.django_db
def test_announcement_auth_headers_rejected_and_redacted(client, access_assertion, sample):
    from uuid import uuid4

    from django.contrib.admin.models import LogEntry

    from apps.controlplane.models import ControlToken
    from apps.support.models import SupportAnnouncement

    staff = get_user_model().objects.create_user(
        username="header-notice-staff", email=EMAIL, is_staff=True, is_superuser=True,
    )
    customer = get_user_model().objects.create_user(username="header-notice-customer")
    _, token = ControlToken.issue(
        user=customer, name="Customer", expires_at=timezone.now() + timedelta(hours=1)
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    auth = {"Authorization": "Bearer " + token}
    url = "/internal/operator/announcements/"
    for field in ("title", "message"):
        payload = {
            "action": "publish", "announcement_id": str(uuid4()),
            "title": "Product notice", "message": "A feature is available.",
            "duration_days": 7, field: sample,
        }
        response = client.post(url, payload, headers=headers, content_type="application/json")
        assert response.status_code == 400
        assert sample not in response.content.decode()
    assert SupportAnnouncement.objects.count() == 0
    assert not LogEntry.objects.filter(change_message="ops:announcement.publish").exists()
    now = timezone.now()
    SupportAnnouncement.objects.create(
        title=sample, message=sample, published_by=staff, published_at=now,
        expires_at=now + timedelta(days=1),
    )
    for path, credentials in (
        (url, headers), ("/control/v1/support/announcements/", auth),
    ):
        response = client.get(path, headers=credentials)
        assert response.status_code == 200
        row = response.json()["announcements"][0]
        assert row["title"] == row["message"] == "[Redacted: credential material]"
    safe = {
        "action": "publish", "announcement_id": str(uuid4()),
        "title": "Authorization settings update",
        "message": "Review your authentication settings. Never share credentials.",
        "duration_days": 1,
    }
    response = client.post(url, safe, headers=headers, content_type="application/json")
    assert response.status_code == 200
    assert response.json()["message"] == safe["message"]


@pytest.mark.django_db
def test_ops_desk_key_service_unavailable_is_retryable(client, access_assertion, monkeypatch):
    get_user_model().objects.create_user(username="outage-staff", email=EMAIL, is_staff=True)
    token = access_assertion()
    headers = {"X-Hookstride-Operator-Assertion": token}
    url = "/internal/operator/tickets/"
    assert client.get(url, headers=headers).status_code == 200
    with monkeypatch.context() as patch:
        patch.setattr(access, "access_keys", lambda *_: None)
        response = client.get(url, headers=headers)
        assert response.status_code == 503
        assert "tickets" not in response.json()
        assert response["Cache-Control"] == "private, no-store"
        assert client.get(url).status_code == 403
    assert client.get(url, headers=headers).status_code == 200



@pytest.mark.django_db
@pytest.mark.parametrize("failed_operation", ["add", "incr"])
def test_ops_desk_rate_limit_outage_fails_closed(client, access_assertion, monkeypatch,
                                               failed_operation):
    from unittest.mock import Mock

    from django.contrib.admin.models import LogEntry

    staff = get_user_model().objects.create_user(
        username="cache-outage-staff", email=EMAIL, is_staff=True, is_superuser=True,
    )
    ticket = SupportTicket.objects.create(
        email="customer@example.test", category="technical",
        subject="Cache outage regression", description="No writes during outage.",
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    detail_url = f"/internal/operator/tickets/{ticket.pk}/"
    payload = {"version": ticket.updated_at.isoformat(), "assignment": "claim"}
    cache_stub = Mock()
    cache_stub.add.return_value = False
    cache_stub.incr.return_value = 1
    getattr(cache_stub, failed_operation).side_effect = ConnectionError("Cache offline")
    with monkeypatch.context() as patch:
        patch.setattr("apps.support.api.cache", cache_stub)
        for url in (
            "/internal/operator/tickets/",
            detail_url,
            "/internal/operator/customers/",
            "/internal/operator/audit/",
            "/internal/operator/support-reports/",
            "/internal/operator/announcements/",
        ):
            response = client.get(url, headers=headers)
            assert response.status_code == 503, url
            assert response["Cache-Control"] == "private, no-store"
            assert set(response.json()) == {"detail"}
            assert "Cache offline" not in response.content.decode()
        response = client.post(detail_url, payload, headers=headers,
                               content_type="application/json")
        assert response.status_code == 503
        ticket.refresh_from_db()
        assert ticket.assigned_to_id is None
        assert not ticket.notes.exists()
        assert not LogEntry.objects.filter(user=staff).exists()
        before = cache_stub.add.call_count
        assert client.get(detail_url).status_code == 403
        assert cache_stub.add.call_count == before
        # A healthy limiter still rejects exhausted quotas; it must not become 503.
        cache_stub.add.side_effect = None
        cache_stub.incr.side_effect = None
        cache_stub.incr.return_value = 241
        assert client.get(detail_url, headers=headers).status_code == 429
        cache_stub.incr.return_value = 1
        assert client.get(detail_url, headers=headers).status_code == 200
        assert client.post(detail_url, payload, headers=headers,
                           content_type="application/json").status_code == 200
        ticket.refresh_from_db()
        assert ticket.assigned_to_id == staff.pk


@pytest.mark.django_db
def test_redesigned_support_preserves_access_version_and_private_notes(client, access_assertion):
    operator = get_user_model().objects.create_user(
        username="new-ops-review", email=EMAIL, is_staff=True,
    )
    other = get_user_model().objects.create_user(username="other-owner", is_staff=True)
    ticket = SupportTicket.objects.create(
        email="customer@example.test", subject="Example support thread",
        description="Please investigate.", category="technical", in_app=True,
    )
    root = "/internal/operator/support/"
    detail = f"{root}{ticket.pk}/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    assert client.get(root).status_code == 403
    listing = client.get(root + "?status=awaiting_human", headers=headers)
    assert listing.status_code == 200
    assert "no-store" in listing.headers["Cache-Control"]
    thread = listing.json()["threads"][0]
    assert thread["id"] == str(ticket.pk)
    assert thread["userEmail"] is None
    assert thread["userOnline"] is None
    assert thread["quotaPct"] is None
    initial = client.get(detail, headers=headers).json()
    assert initial["userEmail"] == ticket.email
    assert initial["messages"][0]["sender"] == "user"

    def post(path, data):
        return client.post(path, data, headers=headers, content_type="application/json")

    first = post(detail + "reply/", {
        "version": initial["version"], "body": "A private operator note", "isNote": True,
    })
    assert first.status_code == 200, first.content
    assert ticket.notes.count() == 1
    assert ticket.notifications.count() == 0
    stale = post(detail + "reply/", {
        "version": initial["version"], "body": "A duplicate reply", "isNote": False,
    })
    assert stale.status_code == 409
    reply = post(detail + "reply/", {
        "version": first.json()["version"], "body": "We are investigating.", "isNote": False,
    })
    assert reply.status_code == 200, reply.content
    ticket.refresh_from_db()
    assert ticket.assigned_to_id == operator.pk
    assert ticket.notes.filter(is_public=True).count() == 1
    assert ticket.notifications.filter(kind="reply").count() == 1

    resolved = post(detail, {"version": reply.json()["version"], "action": "resolve"})
    assert resolved.status_code == 200, resolved.content
    attempted = post(detail + "reply/", {
        "version": resolved.json()["version"], "body": "Not allowed yet", "isNote": False,
    })
    assert attempted.status_code == 403
    invalid_reopen = post(detail, {"version": resolved.json()["version"], "action": "reopen"})
    assert invalid_reopen.status_code == 400
    reopened = post(detail, {
        "version": resolved.json()["version"], "action": "reopen", "reason": "Validate the fix.",
    })
    assert reopened.status_code == 200, reopened.content
    assert ticket.notes.get(content="Validate the fix.").is_public is False

    ticket.assigned_to = other
    ticket.save(update_fields=["assigned_to", "updated_at"])
    version = client.get(detail, headers=headers).json()["version"]
    assert post(detail + "reply/", {
        "version": version, "body": "An unassigned reply", "isNote": False,
    }).status_code == 403

    entries = client.get("/internal/operator/audit/", headers=headers).json()["entries"]
    event = next(entry for entry in entries if entry["category"] == "support")
    assert event["timestamp"] == event["action_time"]
    assert event["target"] == str(ticket.pk)
    assert event["reason"] == ""
    assert all("private operator note" not in entry["change_message"] for entry in entries)


@pytest.mark.django_db
def test_redesigned_read_models_do_not_fabricate_unavailable_data(client, access_assertion):
    get_user_model().objects.create_user(username="ops-read", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    account = Account.objects.create(name="Example workspace", slug="example-workspace")
    project = Project.objects.create(
        account=account, name="Example project", slug="example-project",
    )
    target = Endpoint.objects.create(project=project, name="Receiver", url="https://private.test/hook")
    failure = Event.objects.create(
        endpoint=target, event_type="test.failed", status=Event.Status.FAILED,
        payload={"not_for_ops": "fixture-private-payload"}, last_error="fixture-private-error",
    )
    root = "/internal/operator/"
    for path in ("workspaces/", "billing/", "delivery/"):
        assert client.get(root + path).status_code == 403
    workspace = client.get(root + "workspaces/?q=example-workspace", headers=headers)
    assert workspace.status_code == 200, workspace.content
    result = workspace.json()["workspaces"][0]
    assert result["id"] == str(account.pk)
    assert result["plan"] == "free"
    assert result["accepted"] is None
    assert result["flexCredits"] is None
    assert "private.test" not in workspace.content.decode()
    delivery = client.get(root + "delivery/", headers=headers)
    assert delivery.status_code == 200, delivery.content
    assert delivery.json()["failedDeliveries"][0]["eventId"] == str(failure.pk)
    assert delivery.json()["coverage"]["go"] is False
    assert "fixture-private-" not in delivery.content.decode()
    billing = client.get(root + "billing/", headers=headers)
    assert billing.status_code == 200, billing.content
    assert billing.json()["refunds"] == []
    assert client.post(root + "billing/", {}, headers=headers).status_code == 405


@pytest.mark.django_db
def test_redesigned_incident_and_maintenance_are_audited_private_actions(client, access_assertion):
    staff = get_user_model().objects.create_user(
        username="ops-timeline", email=EMAIL, is_staff=True,
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    root = "/internal/operator/"
    incident_id = uuid.uuid4()
    maintenance_id = uuid.uuid4()
    incident = {
        "id": str(incident_id), "title": "Example incident", "component": "Delivery pipeline",
        "severity": "major", "message": "A private operator update.",
    }
    maintenance = {
        "id": str(maintenance_id), "title": "Example maintenance", "component": "Database",
        "windowStart": "2027-01-02T02:00:00Z", "windowEnd": "2027-01-02T03:00:00Z",
        "message": "A private maintenance plan.",
    }

    def submit(path, body):
        return client.post(root + path, body, headers=headers, content_type="application/json")

    assert client.get(root + "incidents/").status_code == 403
    assert submit("incidents/", incident).status_code == 403
    assert submit("maintenance/", maintenance).status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    opened = submit("incidents/", incident)
    assert opened.status_code == 200, opened.content
    assert opened.json()["publishedToStatusPage"] is False
    replay = submit("incidents/", incident)
    assert replay.status_code == 200
    assert len(replay.json()["updates"]) == 1
    assert submit("incidents/", {**incident, "title": "Conflicting incident"}).status_code == 409
    update = {"version": opened.json()["version"], "status": "resolved", "message": "Recovered."}
    assert submit(f"incidents/{incident_id}/", update).json()["status"] == "resolved"
    assert submit(f"incidents/{incident_id}/", update).status_code == 409
    feed = client.get(root + "incidents/", headers=headers)
    assert feed.json()["incidents"][0]["status"] == "resolved"
    assert feed.json()["incidents"][0]["publishedToStatusPage"] is False
    invalid = submit("maintenance/", {**maintenance, "windowEnd": maintenance["windowStart"]})
    assert invalid.status_code == 400
    planned = submit("maintenance/", maintenance)
    assert planned.status_code == 200, planned.content
    assert planned.json()["publishedToStatusPage"] is False
    assert submit("maintenance/", maintenance).status_code == 200
    close = {"status": "completed"}
    assert submit(f"maintenance/{maintenance_id}/", close).json()["status"] == "completed"
    assert submit(f"maintenance/{maintenance_id}/", close).json()["status"] == "completed"
    audit = client.get(root + "audit/", headers=headers).json()["entries"]
    assert sum(item["action"] == "incident.created" for item in audit) == 1
    assert sum(item["action"] == "maintenance.completed" for item in audit) == 1
    assert all("private operator update" not in row["change_message"] for row in audit)


@pytest.mark.django_db
def test_ops_refund_review_is_scoped_idempotent_and_does_not_execute(
    client, settings, access_assertion,
):
    from django.contrib.admin.models import LogEntry

    staff = get_user_model().objects.create_user(username="refund-ops", email=EMAIL, is_staff=True)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    account = Account.objects.create(slug="refund-workspace", name="Refund workspace")
    project = Project.objects.create(account=account, slug="refund-project", name="Refund project")
    subscription = ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="flex", metadata={"flex_credits": 420},
    )
    charge = BillingRecord.objects.create(
        subscription=subscription, provider="direct", external_id="fixture-charge",
        amount_minor=1000, currency="GHS", status="succeeded", occurred_at=timezone.now(),
    )
    refund = BillingRefund.objects.create(
        billing_record=charge, provider_refund_id="fixture-refund",
        amount_minor=100, currency="GHS", status="needs-attention", requires_review=True,
    )
    root = "/internal/operator/billing/"
    path = root + f"refunds/{refund.pk}/"
    row = client.get(root, headers=headers).json()["refunds"][0]
    body = {
        "version": row["version"], "providerUpdatedAt": row["providerUpdatedAt"],
        "status": "approved", "note": "Reviewed settlement evidence.",
    }

    def publish(data):
        return client.post(path, data, headers=headers, content_type="application/json")

    assert publish(body).status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = {account.pk}
    assert publish(body).status_code == 404
    settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = frozenset()
    assert publish({**body, "amount": 500}).status_code == 400
    accepted = publish(body)
    assert accepted.status_code == 200, accepted.content
    assert accepted.json()["executesRefund"] is False
    assert publish(body).json() == accepted.json()
    assert publish({**body, "status": "dismissed"}).status_code == 409
    assert LogEntry.objects.filter(change_message="ops:billing.refund.approved").count() == 1
    refund.refresh_from_db()
    subscription.refresh_from_db()
    assert refund.status == "needs-attention"
    assert not refund.entitlement_adjusted
    assert refund.requires_review
    assert subscription.metadata["flex_credits"] == 420
    assert client.get(root, headers=headers).json()["refunds"][0]["status"] == "approved"
    refund.status = "processed"
    refund.save(update_fields=["status", "updated_at"])
    assert publish(body).status_code == 409
    assert client.get(root, headers=headers).json()["refunds"][0]["status"] == "flagged"


@pytest.mark.django_db
def test_ops_go_delivery_is_project_scoped_and_never_exposes_raw_failure(
    client, settings, monkeypatch, access_assertion,
):
    from apps.events import go_history

    get_user_model().objects.create_user(username="go-ops", email=EMAIL, is_staff=True)
    account = Account.objects.create(slug="go-workspace", name="Go workspace")
    project = Project.objects.create(account=account, slug="go-project", name="Go project")
    other = Project.objects.create(account=account, slug="other-project", name="Another project")
    target = Endpoint.objects.create(project=project, name="Receiver", url="https://private.test")
    wrong = Endpoint.objects.create(project=other, name="Other", url="https://private-other.test")
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    records = {
        "next": "opaque", "results": [{
            "id": str(uuid.uuid4()), "endpoint": str(target.pk), "status": "failed",
            "attempt_count": 2, "created_at": timezone.now().isoformat(),
            "event_type": "order.paid",
            "last_error": "timeout https://fixture-private-receiver.test",
        }],
    }

    def read(request, scoped, size):
        assert scoped.pk == project.pk
        assert request.query_params["status"] == "failed"
        assert len(request.query_params["from_date"]) == 10
        assert size == 20
        return records

    monkeypatch.setattr(go_history, "event_page", read)
    path = f"/internal/operator/delivery/?project={project.pk}"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    assert client.get(path).status_code == 403
    result = client.get(path, headers=headers)
    assert result.status_code == 200, result.content
    result = result.json()
    assert result["coverage"] == {"go": True, "polling": False, "django_days": 0, "go_days": 7}
    assert result["next_page"] == 2
    row = result["failedDeliveries"][0]
    assert row["destination"] == "Receiver"
    assert row["failedAt"] is None and row["statusCode"] is None
    assert "fixture-private" not in str(row)
    records["results"][0]["endpoint"] = str(wrong.pk)
    assert client.get(path, headers=headers).status_code == 503


@pytest.mark.django_db
def test_ops_workspace_filters_and_balances_hide_partial_go_usage(
    client, settings, access_assertion,
):
    from apps.billing.models import WorkspaceGoAllocation
    from apps.webhooks.models import UsageMonthly
    from apps.webhooks.usage import current_period_start

    staff = get_user_model().objects.create_user(
        username="workspace-ops", email=EMAIL, is_staff=True,
    )
    ws = Account.objects.create(slug="billing-workspace", name="Example workspace")
    project = Project.objects.create(account=ws, slug="paid", name="Paid project")
    staff.first_name = "River"
    staff.last_name = "Person"
    staff.save(update_fields=["first_name", "last_name"])
    AccountMembership.objects.create(account=ws, user=staff, role=AccountMembership.Role.OWNER)
    subscription = ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="flex", metadata={"flex_credits": 120},
    )
    period = current_period_start()
    UsageMonthly.objects.create(
        project=project, period_start=period, events_ingested=20, go_events_ingested=10,
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    path = "/internal/operator/workspaces/"

    def load(query):
        response = client.get(path + query, headers=headers)
        assert response.status_code == 200, response.content
        return response.json()["workspaces"]

    assert load("?plan=free") == []
    assert load("?status=suspended") == []
    row = load("?q=river+person&plan=flex&status=active")[0]
    assert row["accepted"] == 30 and row["acceptedWindow"] == "calendar_month"
    assert row["flexCredits"] == 120 and row["flexCreditScope"] == "unreserved"
    WorkspaceGoAllocation.objects.create(
        workspace=ws, source="flex", subscription=subscription, month=period,
        epoch=1, units=100, project_ids=[str(project.pk)],
        expires_at=timezone.now() + timedelta(days=1),
    )
    row = load("?q=billing-work")[0]
    assert row["accepted"] is None
    assert row["flexCredits"] == 20
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    WorkspaceGoAllocation.objects.all().delete()
    assert load("?q=billing-work")[0]["accepted"] is None


@pytest.mark.django_db
def test_ops_flex_grant_updates_authoritative_metering_once(client, settings, access_assertion):
    from django.contrib.admin.models import LogEntry

    from apps.webhooks.usage import consume_event_quota

    operator = get_user_model().objects.create_user(
        username="credit-ops", email=EMAIL, is_staff=True,
    )
    workspace = Account.objects.create(slug="scoped-flex", name="Flex workspace")
    other = Account.objects.create(slug="other-flex", name="Other workspace")
    project = Project.objects.create(account=workspace, slug="paid", name="Paid project")
    subscription = ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="flex", metadata={"flex_credits": 0},
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    body = {
        "workspaceId": str(workspace.pk), "requestId": str(uuid.uuid4()),
        "action": "grant_flex_credits", "amount": 20, "reason": "Support adjustment.",
    }

    def post(data, slug=workspace.slug):
        return client.post(
            f"/internal/operator/workspaces/{slug}/actions/", data,
            headers=headers, content_type="application/json",
        )

    assert post(body).status_code == 403
    operator.is_superuser = True
    operator.save(update_fields=["is_superuser"])
    assert post({**body, "workspaceId": str(other.pk)}).status_code == 404
    assert post({**body, "amount": 500001}).status_code == 400
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    assert post(body).status_code == 409
    settings.GO_DASHBOARD_PROJECT_ID = ""
    response = post(body)
    assert response.status_code == 200, response.content
    assert response.json()["balanceAfterGrant"] == 20
    consume_event_quota(project, quantity=3)
    assert post(body).json() == response.json()
    assert post({**body, "amount": 10}).status_code == 409
    subscription.refresh_from_db()
    assert subscription.metadata["flex_credits"] == 17
    assert LogEntry.objects.filter(change_message="ops:workspace.credits_granted").count() == 1


@pytest.mark.django_db
def test_redesigned_support_tracks_turns_without_guessing_offline(
    client, access_assertion, monkeypatch,
):
    from apps.controlplane.models import ControlToken

    monkeypatch.setattr("apps.support.human.enqueue_notifications", lambda: None)
    monkeypatch.setattr("apps.operator_dashboard.desk.enqueue_notifications", lambda: None)
    customer = get_user_model().objects.create_user(
        username="support-turn-customer", email="customer@example.test",
    )
    get_user_model().objects.create_user(username="support-turn-ops", email=EMAIL, is_staff=True)
    _, token = ControlToken.issue(
        user=customer, name="test", expires_at=timezone.now() + timedelta(hours=1),
    )
    ticket = SupportTicket.objects.create(
        user=customer, in_app=True, email=customer.email, subject="Support turn",
        description="A customer is asking for next steps.", category="technical",
    )
    ops = {"X-Hookstride-Operator-Assertion": access_assertion()}
    auth = {"Authorization": "Bearer " + token}
    root = "/internal/operator/support/"
    detail = f"{root}{ticket.pk}/"

    def read():
        return client.get(detail, headers=ops).json()

    def reply(version, text, *, private=False, fallback=True):
        return client.post(
            detail + "reply/",
            {"version": version, "body": text, "isNote": private, "emailIfOffline": fallback},
            headers=ops, content_type="application/json",
        )

    initial = read()
    assert initial["userOnline"] is None and initial["offlineEmailAvailable"] is False
    assert reply(initial["version"], "Private note", private=True).status_code == 400
    assert read()["status"] == "awaiting_human"

    respond = reply(initial["version"], "Please confirm your setup.")
    assert respond.status_code == 200, respond.content
    assert respond.json()["emailOutcome"] == "offline_detection_unavailable"
    assert not ticket.notifications.exists()
    assert read()["status"] == "waiting_on_user"
    waiting = client.get(root + "?status=waiting_on_user", headers=ops).json()["threads"]
    assert [row["id"] for row in waiting] == [str(ticket.pk)]
    assert client.get(root + "?status=open", headers=ops).json()["threads"] == []

    note = reply(respond.json()["version"], "Internal note", private=True, fallback=False)
    assert note.status_code == 200
    assert read()["status"] == "waiting_on_user"
    customer_path = f"/control/v1/support/human/{ticket.pk}/"
    update = client.post(
        customer_path, {"version": note.json()["version"], "message": "Setup confirmed."},
        headers=auth, content_type="application/json",
    )
    assert update.status_code == 201, update.content
    assert read()["status"] == "open"
    assert client.get(root + "?status=waiting_on_user", headers=ops).json()["threads"] == []

    ticket.email_required = True
    ticket.save(update_fields=["email_required", "updated_at"])
    designated_email = reply(read()["version"], "Next steps by email.", fallback=False)
    assert designated_email.status_code == 200
    assert designated_email.json()["emailOutcome"] == "queued"
    assert ticket.notifications.get(kind="reply").recipient == customer.email


@pytest.mark.django_db
def test_ops_free_quota_override_is_month_scoped_and_enforced(
    client, settings, access_assertion, monkeypatch,
):
    from apps.webhooks.usage import EventQuotaExceeded, consume_event_quota, current_period_start

    get_user_model().objects.create_user(
        username="quota-ops", email=EMAIL, is_staff=True, is_superuser=True,
    )
    workspace = Account.objects.create(slug="scoped-free", name="Free workspace")
    project = Project.objects.create(account=workspace, slug="free", name="Free project")
    settings.CONTROL_DEFAULT_EVENT_QUOTA = 2
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    body = {
        "workspaceId": str(workspace.pk), "requestId": str(uuid.uuid4()),
        "action": "override_monthly_quota", "amount": 4, "expectedQuota": 2,
        "month": current_period_start().isoformat(), "reason": "Temporary launch window.",
    }
    path = "/internal/operator/workspaces/scoped-free/actions/"

    def post(data):
        return client.post(path, data, headers=headers, content_type="application/json")

    assert post({**body, "expectedQuota": 3}).status_code == 409
    updated = post(body)
    assert updated.status_code == 200, updated.content
    assert updated.json()["quota"] == 4
    consume_event_quota(project, quantity=4)
    with pytest.raises(EventQuotaExceeded):
        consume_event_quota(project, quantity=1)
    assert post(body).json() == updated.json()
    assert post({**body, "amount": 5}).status_code == 409
    report = client.get(
        "/internal/operator/workspaces/?q=scoped-free", headers=headers,
    ).json()["workspaces"][0]
    assert report["quota"] == 4
    later = (current_period_start() + timedelta(days=32)).replace(day=1)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kw: later)
    report = client.get(
        "/internal/operator/workspaces/?q=scoped-free", headers=headers,
    ).json()["workspaces"][0]
    assert report["quota"] == 2


@pytest.mark.django_db
def test_ops_audit_search_filters_before_pagination_without_matching_hidden_suffix(
    client, access_assertion,
):
    from apps.operator_dashboard.desk import audit

    operator = get_user_model().objects.create_user(
        username="audit-ops", email=EMAIL, is_staff=True,
    )
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    account = Account.objects.create(slug="audited-ws", name="Audited")
    audit(operator, account, "workspace.quota_override:hidden-suffix")
    audit(operator, account, "billing.refund.reviewed")
    path = "/internal/operator/audit/"
    rows = client.get(path + "?category=workspace&q=quota", headers=headers).json()["entries"]
    assert [row["action"] for row in rows] == ["workspace.quota_override"]
    assert client.get(path + "?q=hidden-suffix", headers=headers).json()["entries"] == []
    assert len(client.get(path + "?q=operator", headers=headers).json()["entries"]) == 2
    assert client.get(path + "?category=unknown", headers=headers).status_code == 400


@pytest.mark.django_db
def test_ops_runtime_holds_are_scoped_audited_and_do_not_mutate_backlog(
    client, settings, access_assertion,
):
    from django.contrib.admin.models import LogEntry
    from django.db import transaction

    from apps.events.django_admission import AdmissionFreezeConflict, freeze_django_admission
    from apps.webhooks.models import DjangoDeliveryHold

    operator = get_user_model().objects.create_user(
        username="hold-ops", email=EMAIL, is_staff=True,
    )
    account = Account.objects.create(slug="hold-ws", name="Held workspace")
    other = Account.objects.create(slug="peer-ws", name="Peer workspace")
    project = Project.objects.create(account=account, slug="held", name="Held project")
    endpoint = Endpoint.objects.create(project=project, name="Held", url="https://fixture.test/")
    event = Event.objects.create(endpoint=endpoint, event_type="example.event", payload={"a": 1})
    workspace_path = "/internal/operator/workspaces/hold-ws/actions/"
    destination_path = f"/internal/operator/delivery/destinations/{endpoint.pk}/pause/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    common = {"workspaceId": str(account.pk), "reason": "Verify receiver ownership."}
    pause = {
        **common, "requestId": str(uuid.uuid4()), "projectId": str(project.pk),
        "action": "pause_destination",
    }
    suspend = {**common, "requestId": str(uuid.uuid4()), "action": "suspend_workspace"}

    def post(path, body):
        return client.post(path, body, headers=headers, content_type="application/json")

    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = True
    assert post(destination_path, pause).status_code == 403
    operator.is_superuser = True
    operator.save(update_fields=["is_superuser"])
    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = False
    assert post(destination_path, pause).status_code == 503
    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = True
    assert post(destination_path, {**pause, "workspaceId": str(other.pk)}).status_code == 404
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    assert post(destination_path, pause).status_code == 409
    settings.GO_DASHBOARD_PROJECT_ID = ""
    held = post(destination_path, pause)
    assert held.status_code == 200, held.content
    assert held.json()["inFlightMayComplete"] is True
    assert post(destination_path, pause).json() == held.json()
    assert DjangoDeliveryHold.objects.filter(endpoint=endpoint).count() == 1
    if transaction.get_connection().vendor == "postgresql":
        with pytest.raises(AdmissionFreezeConflict, match="Ops delivery hold"):
            freeze_django_admission(
                project_id=project.pk, workspace_id=account.pk, epoch=uuid.uuid4(),
            )
    suspended = post(workspace_path, suspend)
    assert suspended.status_code == 200, suspended.content
    account.refresh_from_db()
    assert not account.is_active
    assert post(workspace_path, {
        **suspend, "requestId": str(uuid.uuid4()), "action": "restore_workspace",
        "holdVersion": suspended.json()["holdVersion"],
    }).status_code == 200
    account.refresh_from_db()
    assert account.is_active
    assert DjangoDeliveryHold.objects.filter(endpoint=endpoint).exists()
    resume = {
        **pause, "requestId": str(uuid.uuid4()), "action": "resume_destination",
        "holdVersion": held.json()["holdVersion"],
    }
    stale = post(destination_path, {**resume, "holdVersion": resume["holdVersion"] + 50})
    assert stale.status_code == 409
    assert post(destination_path, resume).status_code == 200
    assert not DjangoDeliveryHold.objects.exists()
    event.refresh_from_db()
    endpoint.refresh_from_db()
    assert event.status == Event.Status.PENDING and event.attempt_count == 0 and endpoint.is_active
    assert LogEntry.objects.filter(change_message="ops:delivery.destination.paused").count() == 1


@pytest.mark.django_db
def test_django_ops_restore_rejects_independent_account_disable(client, settings, access_assertion):
    from django.db import connection

    from apps.webhooks.models import DjangoDeliveryHold

    if connection.vendor != "postgresql":
        pytest.skip("requires the production activation revision trigger")
    settings.HOOKSTRIDE_OPS_DJANGO_HOLDS_ENABLED = True
    get_user_model().objects.create_superuser(username="hold-fence", email=EMAIL)
    account = Account.objects.create(slug="hold-fence", name="Held")
    Project.objects.create(account=account, slug="held", name="Held")
    path = "/internal/operator/workspaces/hold-fence/actions/"
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    common = {"workspaceId": str(account.pk), "reason": "Verify receiver ownership."}
    suspend = client.post(path, {
        **common, "requestId": str(uuid.uuid4()), "action": "suspend_workspace",
    }, headers=headers, content_type="application/json")
    assert suspend.status_code == 200, suspend.content
    account.refresh_from_db()
    hold = DjangoDeliveryHold.objects.get(workspace=account)
    assert hold.account_activation_revision == account.activation_revision

    # A direct Admin-style write must supersede the Ops activation authority,
    # even when the property is already false.
    Account.objects.filter(pk=account.pk).update(is_active=False)
    account.refresh_from_db()
    assert account.activation_revision > hold.account_activation_revision
    restore = client.post(path, {
        **common, "requestId": str(uuid.uuid4()), "action": "restore_workspace",
        "holdVersion": suspend.json()["holdVersion"],
    }, headers=headers, content_type="application/json")
    assert restore.status_code == 409, restore.content
    account.refresh_from_db()
    assert not account.is_active
    assert DjangoDeliveryHold.objects.filter(pk=hold.pk).exists()
