"""Scope and redaction regressions for projectless delivery support."""

import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ControlToken
from apps.events.go_history import GoHistoryUnavailable
from apps.support.models import SupportConversation
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


@override_settings(SUPPORT_AI_API_KEY="test-key", GO_DASHBOARD_PROJECT_ID="")
class ProjectlessDeliveryDiagnosticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="diagnostics-viewer")
        self.project, self.membership = self.make_project("Payments", "payments")
        _, self.token = ControlToken.issue(
            user=self.user, name="tests", expires_at=timezone.now() + timedelta(minutes=10),
        )

    def make_project(self, label, slug, *, accessible=True):
        account = Account.objects.create(name=label + " workspace", slug=slug + "-workspace")
        project = Project.objects.create(account=account, name=label, slug=slug)
        membership = AccountMembership.objects.create(
            account=account, user=self.user, role=AccountMembership.Role.VIEWER,
        ) if accessible else None
        return project, membership

    def make_delivery(self, project, code):
        endpoint = Endpoint.objects.create(
            project=project, name="Confidential endpoint", url="https://receiver.example/hook",
        )
        event = Event.objects.create(
            endpoint=endpoint, event_type="not-for-support-output", status=Event.Status.FAILED,
            payload={"payload": "CONFIDENTIAL_PAYLOAD"}, attempt_count=1,
        )
        DeliveryAttempt.objects.create(
            event=event, attempt_number=1, status_code=code,
            error="CONFIDENTIAL_ERROR", response_body="CONFIDENTIAL_RESPONSE",
        )
        return event

    def chat(self, question, *, guest=False, **fields):
        auth = {} if guest else {"HTTP_AUTHORIZATION": "Bearer " + self.token}
        response = self.client.post(
            "/control/v1/support/ai/", {"message": question, **fields},
            content_type="application/json", **auth,
        )
        if response.streaming:
            return response.status_code, b"".join(response.streaming_content).decode()
        return response.status_code, response.content.decode()

    def parse_token(self, stream):
        line = next(line for line in stream.splitlines() if line.startswith("data: "))
        return json.loads(line.removeprefix("data: "))["conversation"]

    @patch("apps.support.api.stream_answer")
    def test_infers_sole_project_and_revoked_membership_blocks_history(self, model):
        self.make_delivery(self.project, 401)
        code, body = self.chat("Can you check my delivery logs?")
        self.assertEqual(code, 200)
        self.assertIn("HTTP **401**", body)
        self.assertIn("rejected authorization", body)
        self.assertNotIn("CONFIDENTIAL_", body)
        self.assertNotIn("not-for-support-output", body)

        conversation = SupportConversation.objects.get(user=self.user)
        self.assertIsNone(conversation.project_id)
        self.assertEqual(conversation.lookup_context["authorized_project_ids"], [
            str(self.project.pk),
        ])
        self.membership.is_active = False
        self.membership.save(update_fields=["is_active"])
        status, content = self.chat(
            "What did you find?", conversation=self.parse_token(body),
        )
        self.assertEqual(status, 403)
        self.assertNotIn("HTTP **401**", content)
        model.assert_not_called()

    @patch("apps.support.api.status_for_project")
    def test_ambiguity_and_unavailable_project_name_do_not_query_delivery(self, read):
        self.make_project("Shipping", "shipping")
        self.make_project("Hidden workspace", "hidden", accessible=False)
        for ask in (
            "Check my delivery logs", "Check delivery logs for project Hidden workspace",
            "Check delivery logs for project Unknown workspace",
        ):
            with self.subTest(ask=ask):
                status, body = self.chat(ask)
                self.assertEqual(status, 200)
                self.assertIn("Which project should I check?", body)
                self.assertNotIn("Hidden workspace", body)
        read.assert_not_called()

    @patch("apps.support.api.status_for_project")
    def test_duplicate_authorized_project_names_do_not_choose_one(self, read):
        self.make_project("Payments", "payments-duplicate")
        status, body = self.chat('Check delivery logs in project "Payments"')
        self.assertEqual(status, 200)
        self.assertIn("Which project should I check?", body)
        self.assertNotIn("select_project", body)
        self.assertNotIn("allowance and usage", body)
        read.assert_not_called()

    @patch("apps.support.api.stream_answer")
    def test_exact_project_name_resolves_without_picker(self, model):
        second, _ = self.make_project("Shipping", "shipping")
        self.make_delivery(self.project, 401)
        event = self.make_delivery(second, 503)
        status, body = self.chat(
            'Check delivery logs for project "Shipping"', event_id=str(event.pk),
        )
        self.assertEqual(status, 200)
        self.assertIn("HTTP **503**", body)
        self.assertNotIn("HTTP **401**", body)
        self.assertNotIn("select_project", body)
        model.assert_not_called()

    @patch("apps.support.api.status_for_project")
    def test_guest_is_asked_to_sign_in_without_a_project_lookup(self, read):
        status, body = self.chat("Can you check delivery logs in project Payments?", guest=True)
        self.assertEqual(status, 200)
        self.assertIn("Sign in", body)
        self.assertNotIn("workspace", body)
        read.assert_not_called()

    @patch("apps.events.go_history._read")
    def test_go_project_uses_existing_scoped_read_and_redacts_response(self, read):
        self.make_delivery(self.project, 401)
        eid = str(uuid4())
        read.side_effect = [
            {"results": [{"id": eid}]},
            {"id": eid, "status": "failed", "attempt_count": 2, "attempts": [
                {"attempt_number": 2, "status_code": 429, "response_body": "CONFIDENTIAL"},
                {"attempt_number": 1, "status_code": 502, "error": "CONFIDENTIAL"},
            ]},
        ]
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            status, body = self.chat("Check my delivery logs")
        self.assertEqual(status, 200)
        self.assertIn("HTTP **429**", body)
        self.assertNotIn("HTTP **401**", body)
        self.assertNotIn("CONFIDENTIAL", body)
        self.assertEqual(read.call_args_list[0].args[0], self.project)
        self.assertEqual(read.call_args_list[1].args[1], f"events/{eid}/")

    @patch("apps.events.go_history._read", side_effect=GoHistoryUnavailable)
    def test_go_unavailability_does_not_fall_back_to_stale_django_data(self, read):
        self.make_delivery(self.project, 401)
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)):
            status, body = self.chat("Check my delivery logs")
        self.assertEqual(status, 200)
        self.assertIn("couldn't verify delivery history", body)
        self.assertNotIn("HTTP **401**", body)
        read.assert_called_once()
