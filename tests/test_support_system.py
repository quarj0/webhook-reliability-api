"""Support API security and persistence regressions."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ControlToken
from apps.support.api import conversation_token
from apps.support.models import (
    SupportConversation,
    SupportEmailOutbox,
    SupportTicket,
)
from apps.support.tasks import prune_support_conversations
from apps.webhooks.models import Account, Project


@override_settings(SUPPORT_AI_API_KEY="test-key")
class SupportAPITests(TestCase):
    def setUp(self):
        cache.clear()
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="member@example.com")
        self.account = Account.objects.create(name="Team", slug="support-test-team")
        self.project = Project.objects.create(
            account=self.account, name="Demo", slug="demo"
        )
        AccountMembership.objects.create(
            user=self.user, account=self.account, role=AccountMembership.Role.VIEWER
        )
        _, self.token = ControlToken.issue(
            user=self.user,
            name="Tests",
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def auth(self):
        return {"HTTP_AUTHORIZATION": "Bearer " + self.token}

    def test_guest_cannot_query_private_project(self):
        response = self.client.post(
            "/control/v1/support/ai/",
            {"message": "Why did my event fail?", "project_id": str(self.project.pk)},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(SUPPORT_AI_API_KEY="")
    def test_unconfigured_ai_does_not_create_orphan_chat(self):
        response = self.client.post(
            "/control/v1/support/ai/",
            {"message": "How do I configure a destination?"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(SupportConversation.objects.count(), 0)

    def test_rejects_keys_before_model_call(self):
        response = self.client.post(
            "/control/v1/support/ai/",
            {"message": "Bearer a_secret_token_value_123456789"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(SupportConversation.objects.count(), 0)

    @patch("apps.support.api.stream_answer")
    def test_public_stream_and_history(self, model):
        model.return_value = iter(
            [
                ("delta", "Add an HTTPS destination first."),
                ("usage", {"prompt": 30, "completion": 7}),
            ]
        )
        response = self.client.post(
            "/control/v1/support/ai/",
            {"message": "How do I configure my destination?"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        content = b"".join(response.streaming_content).decode()
        self.assertIn("event: done", content)
        self.assertEqual(SupportConversation.objects.count(), 1)
        self.assertEqual(SupportConversation.objects.first().completion_tokens, 7)

    @patch("apps.support.api.stream_answer")
    def test_project_membership_and_guest_isolation(self, model):
        model.return_value = iter([("delta", "No recent event is available.")])
        response = self.client.post(
            "/control/v1/support/ai/",
            {
                "message": "What happened to my latest delivery?",
                "project_id": str(self.project.pk),
            },
            content_type="application/json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 200)
        b"".join(response.streaming_content)
        conv = SupportConversation.objects.first()
        self.assertEqual(conv.project_id, self.project.pk)
        response = self.client.get(
            "/control/v1/support/ai/",
            {"conversation": conversation_token(conv)},
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(SUPPORT_NOTIFICATION_EMAIL="staff@example.com")
    @patch("apps.support.api.enqueue_notifications")
    def test_ticket_persists_independent_of_email_delivery(self, enqueue):
        response = self.client.post(
            "/control/v1/support/tickets/",
            {
                "subject": "Billing discrepancy",
                "description": "The invoice total is different from checkout.",
                "category": "billing",
                "email": "visitor@example.com",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(SupportTicket.objects.count(), 1)
        self.assertEqual(SupportEmailOutbox.objects.count(), 2)

    def test_normal_workspace_member_cannot_manage_staff_tickets(self):
        response = self.client.get(
            "/control/v1/support/admin/tickets/", **self.auth()
        )
        self.assertEqual(response.status_code, 403)
    def test_other_workspace_project_is_not_visible(self):
        outside = Account.objects.create(name="Outside", slug="outside-test")
        target = Project.objects.create(account=outside, name="Private", slug="private")
        response = self.client.post(
            "/control/v1/support/ai/",
            {
                "message": "Why did my webhook fail?",
                "project_id": str(target.pk),
            },
            content_type="application/json",
            **self.auth(),
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(SupportConversation.objects.count(), 0)

    @override_settings(SUPPORT_CONVERSATION_RETENTION_DAYS=30)
    def test_chat_retention_preserves_ticket_context(self):
        from apps.support.models import SupportConversation, SupportTicket

        old = timezone.now() - timedelta(days=31)
        removable = SupportConversation.objects.create()
        retained = SupportConversation.objects.create()
        SupportTicket.objects.create(
            conversation=retained,
            subject="Investigate an event",
            description="A webhook delivery appears to be missing.",
            category="technical",
            email="visitor@example.com",
        )
        SupportConversation.objects.filter(pk__in=[removable.pk, retained.pk]).update(
            updated_at=old
        )
        prune_support_conversations()
        self.assertFalse(SupportConversation.objects.filter(pk=removable.pk).exists())
        self.assertTrue(SupportConversation.objects.filter(pk=retained.pk).exists())

