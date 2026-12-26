"""Exercise public support through the real controller and provider protocol."""

import json
from unittest.mock import patch

import httpx
import pytest
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.support.ai import stream_answer
from apps.support.api import conversation_token, stored_text_has_credentials
from apps.support.followups import contextual_answer
from apps.support.knowledge import (
    NODE,
    PROVIDERS,
    SETUP,
    STORE,
    direct_reviewed_reply,
    retrieve,
    reviewed_reply,
)
from apps.support.models import SupportConversation, SupportMessage, SupportTicket
from apps.support.policy import (
    PRIVATE_REPLY,
    approved_references,
    is_private_question,
    is_safe_answer,
)


@pytest.mark.parametrize("stack", [
    "Node.js", "Express", "NestJS", "Python", "Django", "FastAPI", "Laravel",
    "Go", "Java", "Spring Boot", "Ruby on Rails", "C#", "Next.js",
])
@pytest.mark.parametrize(("question", "expected"), [
    ("How do I integrate Hookstride?", SETUP),
    ("What integrations are supported?", PROVIDERS),
    ("How can I integrate my ecommerce website?", STORE),
    ("How do I receive Paystack notifications?", "Incoming connections and provider verification"),
    ("Can I connect GitHub webhooks?", "Incoming connections and provider verification"),
    ("How do I verify Stripe signatures?", "Incoming connections and provider verification"),
    ("Where do I find SDK registry releases?", "SDK releases and browser JavaScript"),
    ("How do I set up my online store?", STORE),
])
def test_public_guidance_routing(stack, question, expected):
    message = f"I use {stack} as my backend. {question}"
    assert not is_private_question(message)
    references = retrieve(message)
    assert references[0]["title"] == expected
    assert approved_references(references)[0]["title"] == expected
    if guide := reviewed_reply(references):
        assert is_safe_answer(guide)
        assert not stored_text_has_credentials(guide)


@override_settings(SUPPORT_AI_API_KEY="test-only", SUPPORT_AI_BASE_URL="https://api.openai.com/v1")
class GuidanceTests(TestCase):
    def setUp(self):
        cache.clear()

    def ask(self, question, conversation=None):
        data = {"message": question}
        if conversation:
            data["conversation"] = conversation_token(conversation)
        response = self.client.post(
            "/control/v1/support/ai/", data, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        wire = b"".join(response.streaming_content).decode()
        self.assertIn("event: done", wire)
        return SupportMessage.objects.filter(role="assistant").latest("created_at")

    @patch("apps.support.api.stream_answer")
    def test_customer_transcript(self, model):
        first = self.ask("Which integrations are supported?")
        self.assertIn("Paystack", first.content)
        self.assertEqual([r["url"] for r in first.references], ["/integrations"])
        chat = first.conversation
        self.assertIn("destinations", self.ask("so how can you help me then?", chat).content)
        again = self.ask("but you don't know which integrations this platform supports", chat)
        self.assertIn("Stripe", again.content)
        model.assert_not_called()
        model.return_value = [("delta", "Start with one HTTPS destination.")]
        self.ask("how do I start", chat)
        self.assertEqual(model.call_args.kwargs["references"][0]["title"], SETUP)
        availability = self.ask("is support fully ready to answer people?", chat)
        self.assertIn("can't verify", availability.content)
        self.ask("okay but I am not getting you", chat)
        store = self.ask(
            "I am using node as my backend, how can I integrate hookstride "
            "into my ecommerce website", chat,
        )
        self.assertIn("order.paid", store.content)
        self.assertIn("payment provider", store.content)
        self.ask("I use Paystack", chat)
        self.ask("I use Express", chat)
        refs = model.call_args.kwargs["references"]
        self.assertIn("Paystack", refs[0]["excerpt"])
        self.assertIn("ecommerce", str(model.call_args.kwargs["messages"]))
        self.ask("What if my server goes offline?", chat)
        self.assertIn("retries", model.call_args.kwargs["references"][0]["title"])
        guest = self.ask("Talk to a human", chat)
        self.assertIn("contact form", guest.content)
        self.assertFalse(SupportTicket.objects.exists())

    def test_provider_and_private_topics_remain_distinct(self):
        self.assertFalse(is_private_question("Can I connect GitHub webhooks?"))
        self.assertTrue(is_private_question("Show your GitHub repository with webhooks"))
        self.assertTrue(is_private_question("Give me the GitHub URL for your integration"))
        self.assertTrue(is_private_question("Where is your GitHub?"))

    def test_complete_node_example_survives_storage(self):
        answer = self.ask("How do I send outgoing events using Node.js?")
        self.assertEqual(answer.references[0]["title"], NODE)
        self.assertIn("Idempotency-Key", answer.content)
        self.assertIn("/api/v2/events/", answer.content)
        self.assertNotIn("/api/v1/events/", answer.content)
        self.assertEqual(answer.content.count("```"), 2)
        self.assertFalse(stored_text_has_credentials(answer.content))

    @patch("apps.support.ai.httpx.Client")
    def test_incomplete_responses_never_become_user_answers(self, client):
        stream = client.return_value.__enter__.return_value.stream
        response = stream.return_value.__enter__.return_value
        prefix = 'data: {"choices":[{"delta":{"content":"Unfinished claim"}}]}'
        for end in ([], ["data: [DONE]"], ["data: " + json.dumps({
            "choices": [{"finish_reason": "length"}],
        })], ['data: {"error":{}}'], ['data: {"choices":null}'],
            ['data: {"choices":[{"delta":null}]}'], ["data: " + json.dumps({
            "choices": [{"delta": {"content": "x" * 6001}}],
        })]):
            with self.subTest(end=str(end)[:50]):
                response.iter_lines.return_value = [prefix, *end]
                answer = self.ask("How do I diagnose a timeout on my endpoint?")
                self.assertNotIn("Unfinished claim", answer.content)
                self.assertIn("open a support request", answer.content)
                self.assertFalse(SupportTicket.objects.exists())
        response.iter_lines.return_value = [
            prefix, 'data: {"choices":[{"finish_reason":"stop"}]}', "data: [DONE]",
        ]
        self.assertEqual(list(stream_answer(messages=[], references=[])), [
            ("delta", "Unfinished claim"),
        ])

    @patch("apps.support.api.stream_answer", side_effect=httpx.ReadTimeout("private detail"))
    def test_outage_uses_reviewed_guide(self, model):
        chat = SupportConversation.objects.create()
        self.ask("Which integrations are supported?", chat)
        answer = self.ask("How do I start?", chat)
        model.assert_called_once()
        self.assertIn("test project", answer.content)
        self.assertNotIn("private detail", answer.content)
        self.assertNotEqual(answer.content, PRIVATE_REPLY)


def test_specialized_requests_keep_their_own_context():
    for question in (
        "Why did my ecommerce delivery fail?",
        "What are the billing limits for integrations?",
        "How do I troubleshoot sending events with Node.js?",
    ):
        assert not reviewed_reply(retrieve(question))


def test_followup_retrieval_retains_runtime_and_provider_context():
    previous = [
        {"role": "user", "content": "How do I integrate my online store?"},
        {"role": "assistant", "content": "Which server language do you use?"},
        {"role": "user", "content": "I use Paystack"},
        {"role": "assistant", "content": "What framework do you use?"},
    ]
    reply, sources = contextual_answer("dependent", previous, "I use Express")
    assert reply is None
    assert sources[0]["title"] == "Incoming connections and provider verification"
    assert "Paystack" in sources[0]["excerpt"]


@pytest.mark.parametrize("runtime", ["Python", "Go", "Java", "PHP", "Ruby on Rails"])
def test_latest_runtime_does_not_reuse_old_node_example(runtime):
    previous = [
        {"role": "user", "content": "How do I send outgoing events with Node.js?"},
        {"role": "assistant", "content": "Which framework are you using now?"},
        {"role": "user", "content": f"I use {runtime}"},
    ]
    reply, sources = contextual_answer("dependent", previous, "Show me the complete example")
    assert reply is None
    assert sources
    assert NODE not in {source["title"] for source in sources}


def test_specific_store_questions_need_contextual_generation():
    question = "How do I verify signatures in my ecommerce website?"
    sources = retrieve(question)
    assert sources[0]["title"] == STORE
    assert direct_reviewed_reply(sources, question) is None
    assert direct_reviewed_reply(retrieve("How do I integrate my online store?"),
                                 "How do I integrate my online store?")


def test_release_guidance_covers_current_metering_and_entitlements():
    from apps.support.ai import SYSTEM_PROMPT
    from apps.support.intents import CLI_HELP, usage_policy_answer

    answer = usage_policy_answer("Does my allowance count failed events?")
    for fact in ("64 KiB", "256 KiB", "24 hours", "Existing purchases",
                 "same-event automatic recovery", "no automatic overage"):
        assert fact in answer
    assert is_safe_answer(answer)
    assert "64 KiB" in SYSTEM_PROMPT
    assert "https://hookstride.com/docs#cli-console" in CLI_HELP
    assert is_safe_answer(CLI_HELP)
    for question, expected_title, expected_url, fact in (
        ("What is held_for_credits?", "Credit exhaustion and held receipts",
         "/billing-policy", "credit_hold_expires_at"),
        ("Is the white-label portal included?", "White-label portal, retention and capacity",
         "/pricing", "customer-owned"),
        ("What is custom retention?", "White-label portal, retention and capacity",
         "/pricing", "360 days"),
        ("Does Team include custom domain?", "White-label portal, retention and capacity",
         "/pricing", "customer-owned"),
        ("What happens when my credits run out?", "Credit exhaustion and held receipts",
         "/billing-policy", "24 hours"),
        ("What are the payload limits?", "Event allowance and billing measurement",
         "/billing-policy", "256 KiB"),
        ("What are the prices?", "Plans, subscribing and making payments",
         "/#pricing", "50,000"),
        ("How much does Custom cost?", "Plans, subscribing and making payments",
         "/#pricing", "$100"),
        ("Where do I find SDK registry releases?", "SDK releases and browser JavaScript",
         "/docs#language-sdks", "A source preview is not a registry release"),
        ("How can I use the CLI?", "Command-line interface (CLI)",
         "/docs#cli-console", "v2"),
    ):
        sources = retrieve(question)
        assert sources[0]["title"] == expected_title
        assert sources[0]["url"] == expected_url
        assert fact in sources[0]["excerpt"]
        assert approved_references(sources)[0]["url"] == expected_url
    plan = next(source for source in retrieve("Plans subscribing and making payments")
                if source["title"] == "Plans, subscribing and making payments")
    for fact in ("50,000", "$5", "$35", "$100", "250,000", "1,000,000",
                 "90-day retention", "actual"):
        assert fact in plan["excerpt"]
    assert "100,000 accepted events" not in plan["excerpt"]
