"""Entry-point regressions for contextual, non-authorizing support replies."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.support.api import conversation_token
from apps.support.dashboard_context import asks_for_event_id
from apps.support.knowledge import retrieve
from apps.support.models import SupportConversation, SupportMessage, SupportTicket


@override_settings(SUPPORT_AI_API_KEY="synthetic-key")
class SupportFollowupTests(TestCase):
    def setUp(self):
        cache.clear()

    def ask(self, message, conversation=None):
        body = {"message": message}
        if conversation:
            body["conversation"] = conversation_token(conversation)
        response = self.client.post(
            "/control/v1/support/ai/", body, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        output = b"".join(response.streaming_content).decode()
        self.assertIn("event: done", output)
        return output

    def transcript(self, user, assistant):
        conversation = SupportConversation.objects.create()
        SupportMessage.objects.create(conversation=conversation, role="user", content=user)
        SupportMessage.objects.create(
            conversation=conversation, role="assistant", content=assistant
        )
        return conversation

    @patch("apps.support.api.stream_answer")
    def test_greetings_and_acknowledgments_do_not_need_retrieval_or_a_model(self, model):
        conversation = self.transcript("How do I send a webhook?", "Start with a destination.")
        for message, answer in (
            ("Okay.", "Got it"), ("Thanks!", "welcome"), ("No thanks.", "No problem"),
            ("yeah", "What would you like help with next"),
        ):
            with self.subTest(message=message):
                self.assertIn(answer, self.ask(message, conversation))
        model.assert_not_called()
        self.assertFalse(SupportTicket.objects.exists())

    @patch("apps.support.api.stream_answer")
    def test_affirmative_and_failed_followup_recover_the_current_topic(self, model):
        conversation = self.transcript(
            "How do I check destination authentication after HTTP 401?",
            "Would you like the steps for destination authentication?",
        )
        model.return_value = iter([("delta", "Check your destination authentication method.")])
        self.assertIn(
            "Check your destination authentication method", self.ask("Yeah.", conversation)
        )
        call = model.call_args.kwargs
        self.assertTrue(any("destination" in item["title"].lower() for item in call["references"]))
        self.assertEqual(call["messages"][-1]["content"], "Yeah.")
        self.assertIsNone(call["project_status"])
        model.return_value = iter([
            ("delta", "Compare the receiver and destination configuration.")
        ])
        self.assertIn("Compare the receiver", self.ask("It still doesn’t work.", conversation))
        self.assertTrue(model.call_args.kwargs["references"])
        self.assertFalse(SupportTicket.objects.exists())

    @patch("apps.support.api.stream_answer")
    def test_unresolved_followup_without_evidence_asks_instead_of_claiming_a_cause(self, model):
        self.assertIn("What are you trying to fix", self.ask("Still not working."))
        model.assert_not_called()

    @patch("apps.support.api.stream_answer")
    def test_implicit_human_request_only_offers_ticket_and_declines_are_respected(self, model):
        for message in ("Can someone look into this?", "This isn't helping."):
            with self.subTest(message=message):
                self.assertIn('"kind": "ticket"', self.ask(message))
        self.assertNotIn("event: action", self.ask("I don't want human support."))
        self.assertFalse(SupportTicket.objects.exists())
        model.assert_not_called()

    def test_sdk_and_replay_guidance_never_guesses_release_or_plan_status(self):
        sdk = retrieve("SDK registry releases browser JavaScript")
        self.assertEqual(sdk[0]["url"], "/docs#language-sdks")
        self.assertIn("not a registry release", sdk[0]["excerpt"])
        replay = retrieve("Dead-letter handling automatic replay availability")
        self.assertIn("does not prove", replay[0]["excerpt"])

    def test_event_id_filler_parser_preserves_supported_phrases_and_rejects_noise(self):
        for question in (
            "event id", "event-id", "event_uuid", "identifier",
            "what is the event id?", "what’s the event id",
            "please, remind me of event id again.",
            "could you show me the event id of that event?",
            "give me the uuid for it", "delivery id please!",
        ):
            with self.subTest(question=question):
                self.assertTrue(asks_for_event_id(question))
        for question in (
            "event ids", "what is the event id and password",
            "latest event id", "what is " * 4096 + "not an identifier",
        ):
            with self.subTest(question=question[:80]):
                self.assertFalse(asks_for_event_id(question))
