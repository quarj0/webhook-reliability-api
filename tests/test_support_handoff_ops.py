"""Synthetic signed acceptance across the customer widget API and the existing Ops desk."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import Client
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ControlToken
from apps.support.models import SupportMessage, SupportTicket
from apps.webhooks.models import Account, Endpoint, Event, Project
from tests.test_operator_dashboard import EMAIL
from tests.test_operator_dashboard import access_assertion as imported_access_fixture

ops_access_assertion = imported_access_fixture

CHAT = "/control/v2/support/ai/"
QUEUE = "/internal/operator/tickets/"
HUMAN = "/control/v2/support/human/"


def customer_session(user):
    _, token = ControlToken.issue(
        user=user,
        name="Dashboard session",
        expires_at=timezone.now() + timedelta(hours=1),
    )
    return {"Authorization": f"Bearer {token}"}


def staff_assertion(issue, actor):
    return {"X-Hookstride-Operator-Assertion": issue(email=actor.email)}


def post(browser, route, payload, headers):
    return browser.post(route, payload, content_type="application/json", headers=headers)


def handoff_receipt(response):
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "text/event-stream"
    frames = b"".join(response.streaming_content).decode().strip().split("\n\n")
    actions = [
        json.loads(frame.split("\ndata: ", 1)[1])
        for frame in frames
        if frame.startswith("event: action\n")
    ]
    assert len(actions) == 1
    receipt = actions[0]
    assert receipt["kind"] == "human_handoff"
    return receipt


def pair(request):
    barrier = Barrier(2, timeout=10)

    def run(index):
        close_old_connections()
        try:
            barrier.wait()
            return request(index, Client())
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        return list(executor.map(run, range(2)))


@pytest.mark.django_db(transaction=True)
def test_concurrent_explicit_handoff_queued_claimed_and_replied_once(
    client,
    settings,
    monkeypatch,
    ops_access_assertion,
):
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for real handoff and staff claim locks")

    cache.clear()
    queued_side_effects = []
    monkeypatch.setattr(
        "apps.support.api.enqueue_notifications",
        lambda: queued_side_effects.append("widget"),
    )
    monkeypatch.setattr(
        "apps.operator_dashboard.desk.enqueue_notifications",
        lambda: queued_side_effects.append("desk"),
    )
    monkeypatch.setattr(
        "apps.support.human.enqueue_notifications",
        lambda: queued_side_effects.append("customer"),
    )
    user_model = get_user_model()
    user = user_model.objects.create_user(username="requester", email="requester@example.test")
    other = user_model.objects.create_user(username="outsider", email="outsider@example.test")
    agent_a = user_model.objects.create_user(username="agent-a", email=EMAIL, is_staff=True)
    agent_b = user_model.objects.create_user(
        username="agent-b", email="agent-b@example.test", is_staff=True
    )
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {
        agent_a.email,
        agent_b.email,
        other.email,
    }

    own = Account.objects.create(name="Workspace", slug="acceptance-own")
    foreign = Account.objects.create(name="Foreign", slug="acceptance-other")
    membership = AccountMembership.objects.create(
        user=user, account=own, role=AccountMembership.Role.VIEWER
    )
    project = Project.objects.create(name="Known", slug="known", account=own)
    denied_project = Project.objects.create(name="Other", slug="external", account=foreign)
    endpoint = Endpoint.objects.create(
        project=project, name="Private", url="https://example.test/private"
    )
    event = Event.objects.create(
        endpoint=endpoint,
        event_type="fixture",
        payload={"marker": "NEVER_SHARE_PAYLOAD"},
        status=Event.Status.FAILED,
    )
    payload = {
        "message": "Talk to a person",
        "handoff_request_id": str(uuid4()),
        "project_id": str(project.pk),
        "event_id": str(event.pk),
    }
    customer = customer_session(user)
    stranger = customer_session(other)

    settings.SUPPORT_AI_API_KEY = "isolated-fixture"
    # Start from an existing production-policy conversation, then hand it over.
    # The separate draft versioned price estimate is deliberately not published here.
    quote = post(client, CHAT, {
        "message": "Can I get 1 million credits and what's the charge?",
        "project_id": str(project.pk),
    }, customer)
    assert quote.status_code == 200
    frames = b"".join(quote.streaming_content).decode().strip().split("\n\n")
    assert "newly accepted events" in "".join(frames)
    assert "$62.00" not in "".join(frames)
    token = next(json.loads(frame.split("\ndata: ", 1)[1])["conversation"]
                 for frame in frames if frame.startswith("event: start\n"))
    payload["conversation"] = token
    payload["message"] = "I need someone to ask"
    payload["handoff_topic"] = "billing"

    assert post(client, CHAT, payload, {}).status_code == 403
    assert post(
        client, CHAT, {**payload, "project_id": str(denied_project.pk)}, customer
    ).status_code in {403, 404}
    assert (
        client.get(QUEUE, headers=staff_assertion(ops_access_assertion, other)).status_code == 403
    )

    first, retry = pair(
        lambda _index, browser: handoff_receipt(post(browser, CHAT, payload, customer))
    )
    assert first == retry
    assert first["assigned"] is False
    assert first["status"] == SupportTicket.Status.OPEN
    assert SupportTicket.objects.filter(user=user).count() == 1
    assert "widget" not in queued_side_effects

    ticket = SupportTicket.objects.get(pk=first["ticket_id"])
    SupportMessage.objects.create(
        conversation=ticket.conversation,
        role="user",
        content="Never share private chat text.",
    )
    op = f"{QUEUE}{ticket.pk}/"
    customer_thread = f"{HUMAN}{ticket.pk}/"
    staff = [staff_assertion(ops_access_assertion, actor) for actor in (agent_a, agent_b)]
    queue = client.get(QUEUE, {"assignment": "unassigned", "status": "open"}, headers=staff[0])
    assert queue.status_code == 200
    assert [row["reference"] for row in queue.json()["tickets"]] == [first["reference"]]
    assert client.get(customer_thread, headers=stranger).status_code == 404
    inspection = client.get(op, headers=staff[0]).json()
    assert str(project.pk) in inspection["description"]
    assert ticket.category == SupportTicket.Category.BILLING
    assert "1,000,000 credits" not in inspection["description"]
    assert "NEVER_SHARE_PAYLOAD" not in inspection["description"]
    assert "example.test/private" not in inspection["description"]
    assert inspection["conversation"] == []
    assert inspection["assigned_to"] is None

    # An authorized operator must win an exact, versioned claim before reply.
    unclaimed_reply = {
        "version": inspection["updated_at"], "note": "Before claim", "reply": True,
    }
    assert post(client, op, unclaimed_reply, staff[0]).status_code == 403
    assert ticket.notes.count() == 0

    claim = {
        "version": inspection["updated_at"],
        "assignment": "claim",
        "status": "in_progress",
    }
    claims = pair(lambda index, browser: post(browser, op, claim, staff[index]).status_code)
    assert sorted(claims) == [200, 409]
    winner_index = claims.index(200)
    winner = staff[winner_index]
    ticket.refresh_from_db()
    assert ticket.assigned_to_id == (agent_a, agent_b)[winner_index].pk
    assert client.get(QUEUE, {"assignment": "unassigned"}, headers=winner).json()["tickets"] == []
    assert [
        row["reference"]
        for row in client.get(
            QUEUE,
            {"assignment": "mine"},
            headers=winner,
        ).json()["tickets"]
    ] == [first["reference"]]

    assert client.get(customer_thread, headers=customer).json()["assigned"] is True
    note = {
        "version": ticket.updated_at.isoformat(),
        "note": "Only staff may read this.",
    }
    assert post(client, op, note, winner).status_code == 200
    ticket.refresh_from_db()
    reply = {
        "version": ticket.updated_at.isoformat(),
        "note": "We can help.",
        "reply": True,
    }
    loser = staff[1 - winner_index]
    assert post(client, op, reply, loser).status_code == 403
    assert post(client, op, {**reply, "assignment": "release"}, winner).status_code == 403
    assert post(client, op, {**reply, "assignment": "transfer",
                           "assignee_id": (agent_a, agent_b)[1 - winner_index].pk},
                winner).status_code == 403
    legacy = f"/control/v2/support/admin/tickets/{ticket.pk}/"
    legacy_auth = customer_session((agent_a, agent_b)[winner_index])
    assert client.get(legacy, headers=legacy_auth).status_code == 200
    denied = post(client, legacy, {"note": "Legacy bypass", "reply": True}, legacy_auth)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Use the claimed ticket in the operator support desk."
    assert ticket.notes.count() == 1
    assert post(client, op, reply, winner).status_code == 200
    assert post(client, op, reply, winner).status_code == 409
    thread = client.get(customer_thread, headers=customer)
    assert thread.status_code == 200
    assert thread.json()["reference"] == first["reference"]
    assert [msg["content"] for msg in thread.json()["messages"]] == ["We can help."]
    assert thread.json()["transcript_attached"] is False
    assert thread.json()["transcript"] == []
    assert ticket.notes.count() == 2
    assert ticket.notifications.filter(kind="reply").count() == 1

    # History erasure must not turn the automatic ticket into a legacy-write target.
    erased = client.delete(CHAT, {"conversation": token, "project_id": str(project.pk)},
                           content_type="application/json", headers=customer)
    assert erased.status_code == 200
    ticket.refresh_from_db()
    assert ticket.conversation_id is None
    denied = post(client, legacy, {"note": "Legacy bypass after erase", "reply": True},
                  legacy_auth)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Use the claimed ticket in the operator support desk."
    assert ticket.notes.count() == 2

    # A combined claim/reply race can emit exactly one customer-facing reply.
    second = handoff_receipt(post(client, CHAT, {
        "message": "Talk to a person", "handoff_request_id": str(uuid4()),
        "project_id": str(project.pk),
    }, customer))
    second_ticket = SupportTicket.objects.get(pk=second["ticket_id"])
    second_op = f"{QUEUE}{second_ticket.pk}/"
    version = client.get(second_op, headers=staff[0]).json()["updated_at"]
    combined = {"version": version, "assignment": "claim",
                "note": "One operator response", "reply": True}
    results = pair(
        lambda index, browser: post(browser, second_op, combined, staff[index]).status_code
    )
    assert sorted(results) == [200, 409]
    second_ticket.refresh_from_db()
    assert second_ticket.assigned_to_id == (agent_a, agent_b)[results.index(200)].pk
    assert second_ticket.notes.filter(is_public=True).count() == 1
    assert second_ticket.notifications.filter(kind="reply").count() == 1

    membership.is_active = False
    membership.save(update_fields=["is_active"])
    assert client.get(customer_thread, headers=customer).status_code == 404
    assert client.get(HUMAN, headers=customer).json()["tickets"] == []
    assert post(client, CHAT, payload, customer).status_code in {403, 404}
