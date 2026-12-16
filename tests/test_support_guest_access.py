"""Guest support verification through the real control API and outbox payload."""

import re
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.support.mail import StaleGuestNotice, support_mail_payload
from apps.support.models import SupportEmailOutbox, SupportGuestAccess, SupportTicketNote


@override_settings(SUPPORT_EMAIL_FROM="Hookstride Support <support@example.test>")
class GuestSupportTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.email = "guest@example.test"
        self.enqueue = self.enterContext(patch("apps.support.tasks.deliver_support_outbox.delay"))

    def post(self, url, data):
        return self.client.post(url, data, content_type="application/json")

    def create_guest(self):
        response = self.post("/control/v1/support/tickets/", {
            "category": "account", "subject": "Help with account access",
            "description": "I cannot sign in and need to know the next step.",
            "email": self.email, "guest_portal": True,
        })
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertNotIn("in_app", body)
        self.assertNotIn("guest_session", body)
        ticket_id = body["guest_ticket_id"]
        notice = SupportEmailOutbox.objects.get(ticket_id=ticket_id, kind="confirmation")
        self.assertNotIn("/support/ticket?guest_ticket=", notice.body)
        self.assertIn("We received your request.", notice.body)
        return ticket_id

    def endpoint(self, ticket_id):
        return f"/control/v1/support/guest/{ticket_id}/"

    def issue(self, ticket_id):
        response = self.post(self.endpoint(ticket_id) + "start/", {"email": self.email})
        self.assertEqual(response.status_code, 202)
        notice = SupportEmailOutbox.objects.filter(ticket_id=ticket_id, kind="guest_access").last()
        self.assertIsNotNone(notice)
        payload = support_mail_payload(notice)
        code = re.search(r"\b\d{8}\b", payload["text"]).group()
        self.assertNotIn(code, notice.body)
        self.assertIn(self.email, payload["to"])
        return code, notice

    def test_verified_guest_reads_only_own_public_replies_without_provider_call(self):
        ticket_id = self.create_guest()
        ticket = SupportGuestAccess.objects.get(pk=ticket_id).ticket
        agent = get_user_model().objects.create_user(username="support-agent", is_staff=True)
        SupportTicketNote.objects.create(
            ticket=ticket, author=agent, is_public=True, content="Here is the next step.",
        )
        SupportTicketNote.objects.create(
            ticket=ticket, author=agent, is_public=False, content="Internal only.",
        )
        url = self.endpoint(ticket_id)
        self.assertEqual(self.client.get(url).status_code, 404)
        code, notice = self.issue(ticket_id)
        result = self.post(url + "verify/", {"code": code})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result["Cache-Control"], "private, no-store")
        session = result.json()["guest_session"]
        self.assertNotEqual(SupportGuestAccess.objects.get(pk=ticket_id).session_digest, session)
        self.assertEqual(self.post(url + "verify/", {"code": code}).status_code, 400)
        with self.assertRaises(StaleGuestNotice):
            support_mail_payload(notice)
        auth = {"HTTP_AUTHORIZATION": "SupportGuest " + session}
        thread = self.client.get(url, **auth)
        self.assertEqual(thread.status_code, 200)
        self.assertTrue(thread.json()["can_reply"])
        self.assertEqual(
            [row["content"] for row in thread.json()["messages"]], ["Here is the next step."],
        )
        reply = self.client.post(url, {
            "message": "Thanks. Please let me know what happens next.",
            "version": thread.json()["updated_at"],
        }, content_type="application/json", **auth)
        self.assertEqual(reply.status_code, 201)
        note = ticket.notes.get(guest_author=True)
        self.assertIsNone(note.author_id)
        self.assertTrue(note.is_public and note.is_customer)
        self.assertEqual(self.client.post(url, {
            "message": "Do not duplicate this reply.", "version": thread.json()["updated_at"],
        }, content_type="application/json", **auth).status_code, 409)
        other = self.endpoint(self.create_guest())
        self.assertEqual(self.client.get(other, **auth).status_code, 404)
        self.assertEqual(self.client.post(other, {
            "message": "Wrong ticket.", "version": reply.json()["updated_at"],
        }, content_type="application/json", **auth).status_code, 404)
        self.assertIn(
            self.client.get("/control/v1/support/human/", **auth).status_code, (401, 403),
        )
        self.enqueue.assert_not_called()

    def test_invalid_contact_and_unknown_ticket_return_the_same_response(self):
        real = self.endpoint(self.create_guest()) + "start/"
        payload = {"email": "wrong@example.test"}
        mismatched = self.post(real, payload)
        unknown = self.post(self.endpoint(uuid4()) + "start/", payload)
        self.assertEqual((mismatched.status_code, mismatched.json()), (202, unknown.json()))
        self.assertEqual(unknown.status_code, 202)
        self.assertFalse(SupportEmailOutbox.objects.filter(kind="guest_access").exists())

    def test_attempt_limit_and_expiry_fail_closed(self):
        ticket_id = self.create_guest()
        url = self.endpoint(ticket_id) + "verify/"
        code, _ = self.issue(ticket_id)
        bad_code = "00000000" if code != "00000000" else "00000001"
        for _ in range(5):
            self.assertEqual(self.post(url, {"code": bad_code}).status_code, 400)
        self.assertEqual(self.post(url, {"code": code}).status_code, 400)
        SupportGuestAccess.objects.filter(pk=ticket_id).update(
            attempts=0, challenge_expires_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(self.post(url, {"code": code}).status_code, 400)

    def test_expired_or_rebound_session_cannot_read_ticket(self):
        ticket_id = self.create_guest()
        code, _ = self.issue(ticket_id)
        url = self.endpoint(ticket_id)
        token = self.post(url + "verify/", {"code": code}).json()["guest_session"]
        auth = {"HTTP_AUTHORIZATION": "SupportGuest " + token}
        guest = SupportGuestAccess.objects.get(pk=ticket_id)
        guest.session_expires_at = timezone.now() - timedelta(seconds=1)
        guest.save(update_fields=["session_expires_at"])
        self.assertEqual(self.client.get(url, **auth).status_code, 404)
        guest.session_expires_at = timezone.now() + timedelta(minutes=1)
        guest.save(update_fields=["session_expires_at"])
        guest.ticket.email = "different@example.test"
        guest.ticket.save(update_fields=["email"])
        self.assertEqual(self.client.get(url, **auth).status_code, 404)
