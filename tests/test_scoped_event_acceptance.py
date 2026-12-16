"""Legacy Django execution must enforce the same response permission boundary."""

from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import SimpleTestCase

from apps.api_keys.scopes import key_allows_scope
from apps.controlplane.models import ExternalConsumerIdentity
from apps.webhooks.views import event_acceptance_response


class ScopedAcceptanceTests(SimpleTestCase):
    def setUp(self):
        self.event = SimpleNamespace(
            id=uuid4(), endpoint_id=uuid4(), event_type="scope.test", status="failed",
        )

    def test_write_only_retry_and_replay_only_are_compact(self):
        for scope, created, replay in (
            ("events:write", False, False),
            ("events:replay", True, True),
        ):
            with self.subTest(scope=scope), patch("apps.webhooks.views.EventSerializer") as full:
                result = event_acceptance_response(
                    self.event, SimpleNamespace(scopes=[scope]), created=created, replay=replay,
                )
                self.assertEqual(set(result), {"id", "endpoint", "event_type", "status"})
                full.assert_not_called()

    def test_legacy_read_and_initial_submission_preserve_contract(self):
        for scopes, created, replay in (
            (None, False, True),
            (["events:read", "events:replay"], True, True),
            (["events:write"], True, False),
        ):
            with self.subTest(scopes=scopes), patch("apps.webhooks.views.EventSerializer") as full:
                full.return_value = Mock(data={"id": str(self.event.id), "payload": {}})
                result = event_acceptance_response(
                    self.event, SimpleNamespace(scopes=scopes), created=created, replay=replay,
                )
                self.assertIn("payload", result)

    def test_invalid_scope_sets_do_not_authorize_read(self):
        for scopes in ([], ["events:read", "unknown"], ["events:read", "events:read"]):
            with self.subTest(scopes=scopes):
                self.assertFalse(key_allows_scope(scopes, "events:read"))

    def test_authenticated_external_consumer_retains_existing_contract(self):
        with patch("apps.webhooks.views.EventSerializer") as full:
            full.return_value = Mock(data={"id": str(self.event.id), "payload": {}})
            result = event_acceptance_response(
                self.event, ExternalConsumerIdentity(), created=False,
            )
            self.assertIn("payload", result)

    def test_unknown_principal_does_not_get_history(self):
        with patch("apps.webhooks.views.EventSerializer") as full:
            result = event_acceptance_response(self.event, object(), created=False)
            self.assertEqual(set(result), {"id", "endpoint", "event_type", "status"})
            full.assert_not_called()
