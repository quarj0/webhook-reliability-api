"""The support widget hands over only explicit, authenticated requests."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ControlToken
from apps.support.api import conversation_token
from apps.support.intents import requests_human_support
from apps.support.models import (
    SupportConversation,
    SupportEmailOutbox,
    SupportHandoffReceipt,
    SupportMessage,
    SupportTicket,
)
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project

CHAT = "/control/v2/support/ai/"


def credentials(label):
    user = get_user_model().objects.create_user(
        username=f"{label}@example.invalid", email=f"{label}@example.invalid",
    )
    _, token = ControlToken.issue(user=user, name="Fixture",
                                 expires_at=timezone.now() + timedelta(hours=1))
    return user, {"HTTP_AUTHORIZATION": "Bearer " + token}


def post(client, auth, **fields):
    return client.post(CHAT, {"message": "Talk to a person", **fields},
                       content_type="application/json", **auth)


def events(response):
    assert response.status_code == 200, response.content if not response.streaming else ""
    return {
        name.removeprefix("event: "): json.loads(data.removeprefix("data: "))
        for name, data in (
            chunk.decode().splitlines()[:2] for chunk in response.streaming_content
        )
    }


@override_settings(SUPPORT_AI_API_KEY="")
class HumanHandoffTest(TestCase):
    def setUp(self):
        cache.clear()
        self.user, self.auth = credentials("owner")
        self.other, self.other_auth = credentials("other")
        self.account = Account.objects.create(name="Fixture", slug="fixture-handoff")
        self.project = Project.objects.create(account=self.account, name="Fixture", slug="fixture")
        self.membership = AccountMembership.objects.create(
            user=self.user, account=self.account, role=AccountMembership.Role.VIEWER,
        )

    def test_exact_first_request_queues_once_bypasses_ai_and_never_sends_mail(self):
        key = str(uuid4())
        with patch("apps.support.api.stream_answer") as model:
            initial = events(post(self.client, self.auth, handoff_request_id=key))
            replay = events(post(self.client, self.auth, handoff_request_id=key))
        model.assert_not_called()
        action = initial["action"]
        self.assertEqual(action, replay["action"])
        self.assertEqual(action["kind"], "human_handoff")
        self.assertEqual(action["status"], "open")
        self.assertFalse(action["assigned"])
        self.assertEqual(SupportConversation.objects.count(), 1)
        ticket = SupportTicket.objects.get(pk=action["ticket_id"])
        self.assertTrue(ticket.in_app)
        self.assertFalse(ticket.transcript_shared)
        self.assertFalse(SupportMessage.objects.exists())
        self.assertFalse(SupportEmailOutbox.objects.exists())
        self.assertEqual(post(self.client, self.auth, handoff_request_id=key,
                              project_id=str(self.project.pk)).status_code, 403)
        ticket.status = "closed"
        ticket.save(update_fields=["status"])
        erased = self.client.delete(
            CHAT, {"conversation": initial["start"]["conversation"]},
            content_type="application/json", **self.auth,
        )
        self.assertEqual(erased.status_code, 200)
        self.assertFalse(SupportConversation.objects.exists())
        retry = events(post(self.client, self.auth, handoff_request_id=key))["action"]
        self.assertEqual(retry["ticket_id"], action["ticket_id"])
        self.assertEqual(retry["status"], "closed")
        self.assertEqual(SupportTicket.objects.count(), 1)

    def test_explicit_engineer_and_human_support_requests_queue_without_ai(self):
        for message in (
            "Talk to an engineer",
            "I need human support",
            "Please connect me with a support engineer",
        ):
            self.assertTrue(requests_human_support(message))
            action = events(post(self.client, self.auth, message=message,
                                 handoff_request_id=str(uuid4())))["action"]
            self.assertEqual(action["kind"], "human_handoff")
            self.assertFalse(action["assigned"])
        self.assertEqual(SupportTicket.objects.count(), 3)
        self.assertFalse(SupportEmailOutbox.objects.exists())

    def test_scope_revocation_foreign_user_and_unstructured_context(self):
        chat = SupportConversation.objects.create(
            user=self.user, account=self.account, project=self.project,
        )
        sensitive = "An unrelated private transcript this customer did not agree to share."
        SupportMessage.objects.create(conversation=chat, role="user", content=sensitive)
        fields = {"conversation": conversation_token(chat), "project_id": str(self.project.pk),
                  "handoff_request_id": str(uuid4())}
        self.assertEqual(post(self.client, self.other_auth, **fields).status_code, 404)
        self.assertEqual(post(self.client, self.auth,
                              conversation=fields["conversation"],
                              handoff_request_id=fields["handoff_request_id"]).status_code, 403)
        action = events(post(self.client, self.auth, **fields))["action"]
        ticket = SupportTicket.objects.get(pk=action["ticket_id"])
        self.assertEqual(ticket.attached_project_ids, [str(self.project.pk)])
        self.assertIn(str(self.project.pk), ticket.description)
        self.assertNotIn(sensitive, ticket.description)
        ticket.assigned_to = self.other
        ticket.status = "in_progress"
        ticket.save(update_fields=["assigned_to", "status"])
        self.assertTrue(events(post(self.client, self.auth, **fields))["action"]["assigned"])
        detail = f"/control/v2/support/human/{ticket.pk}/"
        response = self.client.get(detail, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["transcript_attached"])
        self.assertEqual(response.json()["transcript"], [])
        self.membership.is_active = False
        self.membership.save(update_fields=["is_active"])
        self.assertEqual(post(self.client, self.auth, **fields).status_code, 404)
        self.assertEqual(self.client.get(detail, **self.auth).status_code, 404)

    def test_exact_signed_retry_after_history_deletion_keeps_receipt(self):
        chat = SupportConversation.objects.create(
            user=self.user, account=self.account, project=self.project,
        )
        fields = {"conversation": conversation_token(chat), "project_id": str(self.project.pk),
                  "handoff_request_id": str(uuid4())}
        action = events(post(self.client, self.auth, **fields))["action"]
        deleted = self.client.delete(
            CHAT, {key: value for key, value in fields.items() if key != "handoff_request_id"},
            content_type="application/json", **self.auth,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(SupportConversation.objects.filter(pk=chat.pk).exists())
        retry = events(post(self.client, self.auth, **fields))
        self.assertEqual(retry["action"], action)
        self.assertIsNone(retry["start"]["conversation"])
        self.assertEqual(SupportTicket.objects.count(), 1)
        other = SupportConversation.objects.create(
            user=self.user, account=self.account, project=self.project,
        )
        self.assertEqual(post(
            self.client, self.auth, **{**fields, "conversation": conversation_token(other)},
        ).status_code, 403)
        self.membership.is_active = False
        self.membership.save(update_fields=["is_active"])
        self.assertEqual(post(self.client, self.auth, **fields).status_code, 404)
        SupportTicket.objects.get().delete()
        self.assertFalse(SupportHandoffReceipt.objects.exists())

    @override_settings(SUPPORT_AI_API_KEY="isolated-fixture")
    def test_handoff_during_an_inflight_reply_discloses_no_answer_or_transcript(self):
        chat = SupportConversation.objects.create(user=self.user)
        token = conversation_token(chat)
        late_text = "How do I diagnose a timeout on my endpoint?"
        pending = post(self.client, self.auth, conversation=token, message=late_text)
        self.assertTrue(pending.streaming)

        def during_model(**kwargs):
            events(post(
                self.client, self.auth, conversation=token, handoff_request_id=str(uuid4()),
            ))
            yield "delta", "This unfinished answer must not appear."

        with patch("apps.support.api.stream_answer", side_effect=during_model):
            frame = events(pending)
        ticket = SupportTicket.objects.get()
        self.assertEqual(frame["error"]["human_ticket_id"], str(ticket.pk))
        self.assertIn("not sent", frame["error"]["detail"])
        self.assertNotIn("delta", frame)
        self.assertNotIn(late_text, ticket.description)
        self.assertFalse(ticket.transcript_shared)
        self.assertEqual(chat.messages.filter(role="user", content=late_text).count(), 1)

    def test_only_verified_event_metadata_is_attached_and_retries_are_rate_limited(self):
        destination = Endpoint.objects.create(
            project=self.project, name="Never copy this label",
            url="https://receiver.example.invalid/private-resource",
        )
        event = Event.objects.create(
            endpoint=destination, event_type="private.type", status="failed",
            payload={"secret_business_data": "Never copy this body"},
        )
        DeliveryAttempt.objects.create(event=event, attempt_number=1, status_code=429)
        DeliveryAttempt.objects.create(
            event=event, attempt_number=2, status_code=503, response_body="Never copy raw reply",
        )
        fields = {"handoff_request_id": str(uuid4()), "project_id": str(self.project.pk),
                  "event_id": str(event.pk)}
        with patch("apps.support.api.go_history.uses_go_history", return_value=False):
            action = events(post(self.client, self.auth, **fields))["action"]
            for _ in range(7):
                retry = events(post(self.client, self.auth, **fields))["action"]
                self.assertEqual(retry["ticket_id"], action["ticket_id"])
            self.assertEqual(post(self.client, self.auth, **fields).status_code, 429)
        ticket = SupportTicket.objects.get()
        for part in (str(self.project.pk), str(event.pk), str(destination.pk),
                     "Status at handoff: failed", "Event created (UTC):", "Last HTTP status: 503"):
            self.assertIn(part, ticket.description)
        for part in ("private-resource", "secret_business_data", "private.type",
                     "Never copy"):
            self.assertNotIn(part, ticket.description)

    def test_managed_event_handoff_only_retains_verified_safe_context(self):
        destination = Endpoint.objects.create(
            project=self.project, name="NEVER_ATTACH_LABEL", url="https://private.example.invalid/path",
        )
        foreign_account = Account.objects.create(name="Other", slug="handoff-foreign")
        foreign_project = Project.objects.create(
            account=foreign_account, name="Other", slug="other",
        )
        foreign = Endpoint.objects.create(
            project=foreign_project, name="Private", url="https://private.example.invalid/foreign",
        )
        for index, (endpoint, timestamp, http_code) in enumerate((
            (destination.pk, "2026-12-21T17:01:00+02:00", 503),
            (foreign.pk, "2026-12-21T17:01:00+02:00", 503),
            (destination.pk, "not-a-timestamp", True),
        )):
            event_id = str(uuid4())
            receipt = {
                "id": event_id, "endpoint": str(endpoint), "status": "failed",
                "attempt_count": 1, "created_at": timestamp,
                "attempts": [{"attempt_number": 1, "status_code": http_code,
                              "error": "NEVER_ATTACH_SECRET error raw response"}],
                "payload": {"secret": "NEVER_ATTACH_SECRET"},
                "event_type": "NEVER_ATTACH_LABEL",
                "url": "https://private.example.invalid/endpoint",
            }
            with patch("apps.support.api.go_history.uses_go_history", return_value=True), patch(
                "apps.events.go_history._read", return_value=receipt,
            ) as read_go:
                action = events(post(self.client, self.auth, handoff_request_id=str(uuid4()),
                                     project_id=str(self.project.pk), event_id=event_id))["action"]
                read_go.assert_called_once_with(self.project, f"events/{event_id}/", event=True)
            ticket = SupportTicket.objects.get(pk=action["ticket_id"])
            self.assertIn(str(self.project.pk), ticket.description)
            self.assertNotIn("NEVER_ATTACH_SECRET", ticket.description)
            self.assertNotIn("NEVER_ATTACH_LABEL", ticket.description)
            self.assertNotIn("private.example.invalid", ticket.description)
            if index == 1:
                self.assertNotIn(str(foreign.pk), ticket.description)
                self.assertNotIn(event_id, ticket.description)
                self.assertNotIn("Last HTTP status", ticket.description)
            else:
                self.assertIn(event_id, ticket.description)
                self.assertIn(str(destination.pk), ticket.description)
                if index == 0:
                    self.assertIn(
                        "Event created (UTC): 2026-12-21T15:01:00+00:00", ticket.description,
                    )
                    self.assertIn("Last HTTP status: 503", ticket.description)
                else:
                    self.assertNotIn("Event created (UTC)", ticket.description)
                    self.assertNotIn("Last HTTP status", ticket.description)

    def test_guest_missing_key_incidental_offers_and_quoted_text_never_queue(self):
        key = str(uuid4())
        self.assertEqual(post(self.client, {}, handoff_request_id=key).status_code, 403)
        legacy = events(post(self.client, self.auth))
        self.assertIn("contact form", legacy["delta"]["text"])
        self.assertNotIn("action", legacy)
        legacy_again = events(post(
            self.client, self.auth, conversation=legacy["start"]["conversation"],
        ))
        self.assertNotIn("action", legacy_again)
        for message in (
            "I had a delivery incident.",
            "My MFA reset failed.",
            "Can I verify whether support is online?",
            'The site says "talk to a person".',
            "I do not want to talk to a person",
            "Please explain how others can talk to a human.",
            "I do not need human support",
            "My engineer says to talk to a support engineer.",
        ):
            self.assertFalse(requests_human_support(message))
            self.assertEqual(post(self.client, self.auth, message=message,
                                  handoff_request_id=key).status_code, 503)
        self.assertFalse(SupportTicket.objects.exists())
        self.assertEqual(SupportConversation.objects.count(), 1)


@override_settings(SUPPORT_AI_API_KEY="")
class ConcurrentHandoffTest(TransactionTestCase):
    def test_concurrent_first_and_existing_requests_get_same_ticket(self):
        if connection.vendor != "postgresql":
            self.skipTest("Concurrency requires PostgreSQL row/unique locks")
        cache.clear()
        user, auth = credentials("parallel")
        existing = SupportConversation.objects.create(user=user)
        for fields in (
            {"handoff_request_id": str(uuid4())},
            {"conversation": conversation_token(existing), "handoff_request_id": str(uuid4())},
        ):
            barrier = Barrier(2)

            def submit(barrier=barrier, fields=fields):
                close_old_connections()
                try:
                    barrier.wait(timeout=5)
                    return events(post(Client(), auth, **fields))["action"]["ticket_id"]
                finally:
                    close_old_connections()

            with ThreadPoolExecutor(max_workers=2) as pool:
                left, right = [pool.submit(submit) for _ in range(2)]
                self.assertEqual(left.result(timeout=20), right.result(timeout=20))
        self.assertEqual(SupportTicket.objects.count(), 2)
        self.assertFalse(SupportEmailOutbox.objects.exists())
