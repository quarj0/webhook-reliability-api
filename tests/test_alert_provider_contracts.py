"""Offline assertions for external notification provider request contracts."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import TestCase
from uuid import UUID

from apps.alerts.providers import PAGERDUTY_EVENTS_URL, provider_payload, provider_target

DISCORD = "https://discord.com/api/webhooks/123456789012345678/" + "x" * 32
TEAMS_BASE = "https://defaultabc.environment.api.powerplatform.com/powerautomate/automations/direct/"
TEAMS_ACTION = "workflows/" + "abc1" * 8 + "/triggers/manual/paths/invoke"
TEAMS_QUERY = "?api-version=1&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=" + "x" * 43
KEY = "abc1" * 8


class AlertProviderContractTests(TestCase):
    def setUp(self):
        self.alert = SimpleNamespace(
            pk=UUID(int=1), project_id=UUID(int=2), destination_id=UUID(int=3),
            created_at=datetime(2026, 12, 5, tzinfo=UTC),
        )
        self.message = {"subject": "Delivery failed", "text": "Redacted metadata only."}

    def test_discord_incoming_webhook_and_no_mentions(self):
        self.assertEqual(provider_target("discord", {"url": DISCORD})["url"], DISCORD)
        body = provider_payload("discord", self.alert, self.message, kind="failure")
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertEqual(body["flags"], 4)
        self.assertIn(self.message["subject"], body["content"])

    def test_teams_workflow_url_scale_unit_variants_and_card(self):
        for scale in ("", "cu/20/"):
            with self.subTest(scale=scale):
                url = TEAMS_BASE + scale + TEAMS_ACTION + TEAMS_QUERY
                self.assertEqual(provider_target("teams", {"url": url})["url"], url)
        body = provider_payload("teams", self.alert, self.message, kind="failure")
        self.assertEqual(body["type"], "message")
        attachment, = body["attachments"]
        self.assertEqual(attachment["contentType"], "application/vnd.microsoft.card.adaptive")
        self.assertEqual(attachment["content"]["body"][1]["text"], self.message["text"])

    def test_unrelated_routes_and_extra_parameters_are_rejected(self):
        teams = TEAMS_BASE + TEAMS_ACTION + TEAMS_QUERY
        for kind, url in (
            ("discord", DISCORD.replace("discord.com", "discord.com.example.invalid")),
            ("discord", DISCORD + "?wait=true"),
            ("teams", teams.replace("powerplatform.com", "powerplatform.com.example.invalid")),
            ("teams", teams.replace("/paths/invoke", "/other")),
            ("teams", teams + "&extra=true"),
            ("teams", teams.replace("&sv=1.0", "")),
            ("teams", teams.replace("&sv=1.0", "&sig=duplicate")),
            ("teams", teams.replace("https://", "https://user@")),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValueError) as exc:
                provider_target(kind, {"url": url})
            self.assertNotIn(url, str(exc.exception))

    def test_pagerduty_uses_a_fixed_target_and_durable_dedup_keys(self):
        self.assertEqual(
            provider_target("pagerduty", {"routing_key": KEY}),
            {"url": PAGERDUTY_EVENTS_URL, "secret": KEY},
        )
        for data in ({"routing_key": "short"}, {"routing_key": KEY, "url": DISCORD}):
            with self.assertRaises(ValueError):
                provider_target("pagerduty", data)
        failure = provider_payload(
            "pagerduty", self.alert, self.message, kind="failure", secret=KEY,
        )
        self.assertEqual(failure["event_action"], "trigger")
        self.assertEqual(failure["payload"]["severity"], "error")
        self.assertIn(str(self.alert.pk), failure["dedup_key"])
        opened = provider_payload(
            "pagerduty", self.alert, self.message, kind="circuit_opened", secret=KEY,
        )
        self.alert.pk = UUID(int=4)
        repeated_open = provider_payload(
            "pagerduty", self.alert, self.message, kind="circuit_opened", secret=KEY,
        )
        self.assertEqual(repeated_open["dedup_key"], opened["dedup_key"])
        self.assertNotEqual(repeated_open["dedup_key"], failure["dedup_key"])
        with self.assertRaises(ValueError):
            provider_payload(
                "pagerduty", self.alert, self.message, kind="delivery_recovered", secret=KEY,
            )
