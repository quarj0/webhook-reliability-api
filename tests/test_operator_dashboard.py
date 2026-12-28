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

    from django.core.cache import cache
    from django.db import close_old_connections, connection
    from django.test import Client

    from apps.controlplane.models import ControlToken

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for actual row-lock contention")

    cache.clear()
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
                    {"version": version, "assignment": "claim",
                     "note": f"Staff reply {index}", "reply": True},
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

    from django.core.cache import cache
    from django.db import close_old_connections, connection
    from django.test import Client

    from apps.support.models import SupportConversation

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for actual row-lock contention")

    cache.clear()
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
def test_in_app_ops_reply_claim_version_and_legacy_assigned_write_fence(
    client, settings, access_assertion,
):
    from apps.controlplane.models import ControlToken

    staff = get_user_model().objects.create_user(
        username="owner-operator", email=EMAIL, is_staff=True,
    )
    other = get_user_model().objects.create_user(
        username="other-operator", email="other-operator@example.test", is_staff=True,
    )
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {staff.email, other.email}
    owner_header = {"X-Hookstride-Operator-Assertion": access_assertion()}
    other_header = {"X-Hookstride-Operator-Assertion": access_assertion(email=other.email)}
    _, token = ControlToken.issue(
        user=staff, name="Legacy operator", expires_at=timezone.now() + timedelta(hours=1),
    )
    legacy_header = {"Authorization": "Bearer " + token}
    ticket = SupportTicket.objects.create(
        in_app=True, email="customer@example.test", subject="In-app request",
        description="Synthetic.", category="technical",
    )
    url = f"/internal/operator/tickets/{ticket.pk}/"
    legacy = f"/control/v1/support/admin/tickets/{ticket.pk}/"
    version = client.get(url, headers=owner_header).json()["updated_at"]
    payload = {"version": version, "note": "One response", "reply": True}

    def post(data, headers=owner_header):
        return client.post(url, data, headers=headers, content_type="application/json")

    assert post(payload).status_code == 403
    assert ticket.notes.count() == 0
    # Combined exact claim+reply is still supported by the legacy Ops UI.
    assert post({**payload, "assignment": "claim"}).status_code == 200
    assert post({**payload, "assignment": "claim"}).status_code == 409
    ticket.refresh_from_db()
    assert ticket.assigned_to_id == staff.pk
    version = ticket.updated_at.isoformat()
    payload["version"] = version
    assert post(payload, other_header).status_code == 403
    assert post({**payload, "assignment": "release"}).status_code == 403
    assert post({**payload, "assignment": "transfer", "assignee_id": other.pk}).status_code == 403
    assert client.get(legacy, headers=legacy_header).status_code == 200
    deny = client.post(legacy, {"note": "Bypass", "reply": True},
                       headers=legacy_header, content_type="application/json")
    assert deny.status_code == 403
    assert deny.json()["detail"] == "Use the claimed ticket in the operator support desk."
    assert ticket.notes.count() == 1
    assert ticket.notifications.filter(kind="reply").count() == 1
    # Production's manual, unassigned v1 support channel remains available.
    manual = SupportTicket.objects.create(
        in_app=True, email="customer@example.test", subject="Manual request",
        description="Synthetic.", category="technical",
    )
    response = client.post(f"/control/v1/support/admin/tickets/{manual.pk}/",
                           {"note": "Manual reply", "reply": True},
                           headers=legacy_header, content_type="application/json")
    assert response.status_code == 200
    assert manual.notes.count() == 1


@pytest.mark.django_db(transaction=True)
def test_legacy_go_delivery_bridge_queue_scope_and_bounded_report(
    client, settings, access_assertion, monkeypatch,
):
    from uuid import uuid4

    from apps.webhooks.models import DeliveryAttempt

    route = "/internal/operator/delivery/"
    assertion = {"X-Hookstride-Operator-Assertion": access_assertion()}
    assert client.get(route).status_code == 403
    assert client.get(route, headers=assertion).status_code == 403  # Not staff.
    get_user_model().objects.create_user(username="diagnostic-operator", email=EMAIL, is_staff=True)
    account = Account.objects.create(name="Sensitive customer name", slug="diagnostic")
    legacy = Project.objects.create(account=account, name="Legacy phone", slug="legacy")
    go = Project.objects.create(account=account, name="Go handoff", slug="go")
    pilot = Project.objects.create(account=account, name="Go pilot", slug="pilot")
    settings.GO_DASHBOARD_PROJECT_ID = str(pilot.pk)
    now = timezone.now()

    def fixture(project, state, **kwargs):
        endpoint = Endpoint.objects.create(
            project=project, name="private receiver", url="https://private.example.test",
        )
        return Event.objects.create(
            endpoint=endpoint, event_type="private.event", payload={"secret": "raw-private-body"},
            status=state, **kwargs,
        )

    failed = fixture(legacy, Event.Status.FAILED, attempt_count=2, last_error="private raw error")
    DeliveryAttempt.objects.create(
        event=failed, attempt_number=2, status_code=503,
        request_headers={"Authorization": "secret-token"}, response_body="private raw response",
    )
    fixture(legacy, Event.Status.PENDING, next_attempt_at=now - timedelta(seconds=1))
    fixture(legacy, Event.Status.PENDING, next_attempt_at=now + timedelta(hours=1))
    fixture(legacy, Event.Status.DELIVERING)
    old = fixture(legacy, Event.Status.FAILED)
    Event.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=40))
    for project in (go, pilot):
        fixture(project, Event.Status.PENDING)
        fixture(project, Event.Status.FAILED)
    # Existing historical Django rows may remain after Go handoff.
    Project.objects.filter(pk=go.pk).update(django_admission_epoch=uuid4())

    response = client.get(route + "?days=7&page=1", headers=assertion)
    assert response.status_code == 200, response.content
    assert "no-store" in response["Cache-Control"]
    report = response.json()
    assert report["coverage"] == "legacy_django_production_excluding_go_handoffs"
    assert report["window_basis"] == "accepted_at"
    assert report["go"] == {"available": False, "report": None}
    assert report["queue"]["due"] == 1 and report["queue"]["scheduled"] == 1
    assert report["queue"]["delivering"] == 1 and report["queue"]["expired"] == 1
    assert report["queue"]["oldest_due_seconds"] >= 0
    assert report["failed_count"] == 1 and report["next_page"] is None
    assert report["failed_deliveries"] == [{
        "eventId": str(failed.pk), "workspaceId": str(account.pk), "projectId": str(legacy.pk),
        "destinationId": str(failed.endpoint_id), "attempts": 2, "httpStatus": 503,
        "lastAttemptAt": report["failed_deliveries"][0]["lastAttemptAt"],
        "failure": "The receiver reported a server failure.",
    }]
    assert report["failed_deliveries"][0]["lastAttemptAt"]
    for secret in (
        "Sensitive customer name", "private receiver", "raw-private-body", "private.event",
        "private.example.test", "secret-token", "private raw response", "private raw error",
    ):
        assert secret not in response.content.decode()
    assert client.get(route + "?days=1&days=7", headers=assertion).status_code == 400
    assert client.get(route + "?project=anything", headers=assertion).status_code == 400
    assert client.get(route + "?page=1001", headers=assertion).status_code == 400
    assert client.post(route, headers=assertion).status_code == 405
    monkeypatch.setattr("apps.operator_dashboard.legacy_delivery._LIMIT", 2)
    fixture(legacy, Event.Status.FAILED)
    fixture(legacy, Event.Status.FAILED)
    report = client.get(route, headers=assertion).json()
    assert report["queue"] is None and report["queue_lower_bound"] == 3
    assert report["failed_count"] is None and report["failed_count_lower_bound"] == 3
    settings.GO_DASHBOARD_PROJECT_ID = "not-a-target"
    assert client.get(route, headers=assertion).status_code == 503


@pytest.mark.django_db(transaction=True)
def test_concurrent_legacy_delivery_report_uses_one_authority_snapshot(
    client, settings, access_assertion, monkeypatch,
):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    from django.db import close_old_connections, connection, connections

    from apps.operator_dashboard import legacy_delivery

    if connection.vendor != "postgresql":
        pytest.skip("Requires production PostgreSQL snapshot isolation.")
    settings.GO_DASHBOARD_PROJECT_ID = ""
    get_user_model().objects.create_user(username="snapshot-operator", email=EMAIL, is_staff=True)
    account = Account.objects.create(name="Snapshot scope", slug="snapshot")
    project = Project.objects.create(account=account, name="Legacy", slug="legacy")
    endpoint = Endpoint.objects.create(
        project=project, name="Receiver", url="https://receiver.example.test",
    )
    Event.objects.create(endpoint=endpoint, event_type="test", payload={}, status="pending")
    failed = Event.objects.create(endpoint=endpoint, event_type="test", payload={}, status="failed")
    real_queue = legacy_delivery._queue

    def handoff():
        close_old_connections()
        try:
            Project.objects.filter(pk=project.pk).update(django_admission_epoch=uuid4())
        finally:
            connections.close_all()

    def queue_then_handoff(*args):
        with connection.cursor() as cursor:
            cursor.execute("SHOW transaction_isolation")
            assert cursor.fetchone()[0] == "repeatable read"
            cursor.execute("SHOW transaction_read_only")
            assert cursor.fetchone()[0] == "on"
        result = real_queue(*args)
        # A different autocommit connection completes authority handoff after
        # the queue SELECT but before failed-count and page SELECTs.
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(handoff).result(timeout=5)
        return result

    monkeypatch.setattr(legacy_delivery, "_queue", queue_then_handoff)
    headers = {"X-Hookstride-Operator-Assertion": access_assertion()}
    route = "/internal/operator/delivery/"
    report = client.get(route, headers=headers)
    assert report.status_code == 200, report.content
    data = report.json()
    assert data["queue"]["due"] == 1 and data["failed_count"] == 1
    assert data["failed_deliveries"][0]["eventId"] == str(failed.pk)
    monkeypatch.setattr(legacy_delivery, "_queue", real_queue)
    current = client.get(route, headers=headers)
    assert current.status_code == 200
    assert current.json()["queue"]["due"] == 0
    assert current.json()["failed_count"] == 0
    assert current.json()["failed_deliveries"] == []


@pytest.mark.django_db
def test_support_recovery_hold_requires_distinct_reviewer_and_never_grants_reset(
    client, settings, access_assertion,
):
    from apps.controlplane.models import ControlToken

    second_email = "supervisor@example.test"
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {EMAIL, second_email}
    staff = get_user_model().objects.create_user(username="requester", email=EMAIL, is_staff=True)
    supervisor = get_user_model().objects.create_user(
        username="supervisor", email=second_email, is_staff=True, is_superuser=True,
    )
    customer = get_user_model().objects.create_user(username="locked", email="locked@example.test")
    token, _ = ControlToken.issue(
        user=customer, name="Existing login", expires_at=timezone.now() + timedelta(hours=1),
    )
    ticket = SupportTicket.objects.create(
        user=customer, assigned_to=staff, category="account", email=customer.email,
        subject="Lost MFA", description="Account recovery request",
    )
    url = f"/internal/operator/tickets/{ticket.pk}/"
    first = {"X-Hookstride-Operator-Assertion": access_assertion()}
    second = {"X-Hookstride-Operator-Assertion": access_assertion(
        email=second_email, sub="supervisor-fixture-subject",
    )}

    def transition(state, headers=first):
        ticket.refresh_from_db()
        return client.post(url, {
            "version": ticket.updated_at.isoformat(), "recovery_state": state,
            "note": "Independent evidence remains unverified.",
        }, headers=headers, content_type="application/json")

    assert transition("awaiting_evidence").status_code == 200
    assert transition("unverified_hold").status_code == 403
    staff.is_superuser = True
    staff.save(update_fields=["is_superuser"])
    assert transition("review_required").status_code == 200
    assert transition("unverified_hold").status_code == 403
    staff.is_superuser = False
    staff.save(update_fields=["is_superuser"])
    response = transition("unverified_hold", second)
    assert response.status_code == 200, response.content
    ticket.refresh_from_db()
    assert ticket.recovery_evidence_requested_by == staff
    assert ticket.recovery_hold_by == supervisor
    assert ticket.recovery_hold_until > timezone.now() + timedelta(hours=71)
    assert response.json()["recovery_identity_verified"] is False
    assert response.json()["recovery_reset_available"] is False
    assert transition("approved", second).status_code == 400
    foreign_account = Account.objects.create(name="Other", slug="other-recovery-scope")
    foreign = SupportTicket.objects.create(
        user=customer, account=foreign_account, assigned_to=staff, category="security",
        email=customer.email, subject="Incorrectly linked workspace", description="Denied hold",
        recovery_state="review_required", recovery_evidence_requested_by=staff,
    )
    response = client.post(f"/internal/operator/tickets/{foreign.pk}/", {
        "version": foreign.updated_at.isoformat(), "recovery_state": "unverified_hold",
        "note": "Independent evidence remains unverified.",
    }, headers=second, content_type="application/json")
    assert response.status_code == 403
    # Passing the hold never becomes proof, a login or authorization to reset.
    ticket.recovery_hold_until = timezone.now() - timedelta(seconds=1)
    ticket.save(update_fields=["recovery_hold_until"])
    response = client.get(url, headers=second)
    assert response.json()["recovery_reset_available"] is False
    assert response.json()["recovery_identity_verified"] is False
    assert transition("cancelled").status_code == 200
    assert transition("awaiting_evidence").status_code == 400
    token.refresh_from_db()
    assert token.is_active
    assert ticket.notes.filter(is_public=True).count() == 0
    assert ticket.notifications.count() == 0
