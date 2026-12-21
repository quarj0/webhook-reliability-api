import base64
import io
import json
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings

from apps.webhooks.metrics import delivery_window_snapshot
from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.signing_secrets import decrypt_signing_secret
from apps.webhooks.tasks import deliver_event

OLD = base64.urlsafe_b64encode(b"a" * 32).decode()
NEW = base64.urlsafe_b64encode(b"b" * 32).decode()


class DestinationKeyEncryptionTests(TestCase):
    def setUp(self):
        self.project = Project.objects.create(
            account=Account.objects.create(name="Encrypted", slug="encrypted"),
            name="Test",
            slug="test",
        )

    def endpoint(self, secret="raw-secret-must-not-be-in-database"):
        return Endpoint.objects.create(
            project=self.project,
            name="Receiver",
            url="https://example.com/hook",
            signing_secret=secret,
        )

    def stored(self, endpoint):
        with connection.cursor() as cursor:
            pk = Endpoint._meta.get_field("id").get_db_prep_value(endpoint.pk, connection)
            cursor.execute(
                "SELECT signing_secret, signing_secret_ciphertext "
                "FROM webhooks_endpoint WHERE id = %s",
                [pk],
            )
            return cursor.fetchone()

    def test_create_bulk_create_and_rotation_never_persist_plaintext(self):
        endpoint = self.endpoint()
        legacy, encrypted = self.stored(endpoint)
        self.assertEqual(legacy, "")
        self.assertNotIn(endpoint.signing_secret, encrypted)
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.signing_secret, "raw-secret-must-not-be-in-database")
        endpoint.signing_secret = "rotated-secret"
        endpoint.save(update_fields=["signing_secret", "updated_at"])
        self.assertEqual(self.stored(endpoint)[0], "")
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.signing_secret, "rotated-secret")
        bulk = Endpoint(
            project=self.project,
            name="Bulk",
            url="https://example.com/h",
            signing_secret="bulk-plain",
        )
        Endpoint.objects.bulk_create([bulk])
        self.assertEqual(self.stored(bulk)[0], "")
        self.assertNotIn("bulk-plain", self.stored(bulk)[1])
        self.assertEqual(Endpoint.objects.get(pk=bulk.pk).signing_secret, "bulk-plain")

    def test_ciphertext_is_bound_to_project_and_destination(self):
        endpoint = self.endpoint()
        ciphertext = self.stored(endpoint)[1]
        with self.assertRaises(ValueError):
            decrypt_signing_secret(ciphertext, self.project.pk, self.project.pk)
        with self.assertRaises(ValueError):
            decrypt_signing_secret(ciphertext, endpoint.pk, endpoint.pk)
        with self.assertRaises(ValueError):
            decrypt_signing_secret(ciphertext[:-4] + "AAAA", endpoint.pk, self.project.pk)

    def test_ciphertext_like_user_input_is_encrypted_as_plaintext_not_trusted(self):
        raw = "hs-signing:v1:k1:not-valid-ciphertext"
        endpoint = self.endpoint(raw)
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.signing_secret, raw)
        self.assertNotEqual(self.stored(endpoint)[1], raw)

    def test_backfill_rotation_and_strict_reads_preserve_receiver_key(self):
        with override_settings(
            WEBHOOK_SIGNING_WRITE_MODE="legacy", WEBHOOK_SIGNING_ALLOW_PLAINTEXT=True
        ):
            endpoint = self.endpoint("unchanged-at-the-receiver")
        self.assertEqual(self.stored(endpoint), ("unchanged-at-the-receiver", ""))
        output = io.StringIO()
        with self.assertRaises(CommandError):
            call_command("protect_signing_secrets", execute=True, stdout=output)
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"old": OLD}), WEBHOOK_SIGNING_ACTIVE_KEY_ID="old"
        ):
            call_command(
                "protect_signing_secrets", project=str(self.project.pk), execute=True, stdout=output
            )
            endpoint.refresh_from_db()
            self.assertEqual(endpoint.signing_secret, "unchanged-at-the-receiver")
            before = self.stored(endpoint)[1]
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"old": OLD, "next": NEW}),
            WEBHOOK_SIGNING_ACTIVE_KEY_ID="next",
        ):
            endpoint.refresh_from_db()
            self.assertEqual(endpoint.signing_secret, "unchanged-at-the-receiver")
            call_command("protect_signing_secrets", all_projects=True, execute=True, stdout=output)
            after = self.stored(endpoint)[1]
            self.assertNotEqual(before, after)
            self.assertIn(":next:", after)
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"next": NEW}),
            WEBHOOK_SIGNING_ACTIVE_KEY_ID="next",
            WEBHOOK_SIGNING_ALLOW_PLAINTEXT=False,
        ):
            endpoint.refresh_from_db()
            self.assertEqual(endpoint.signing_secret, "unchanged-at-the-receiver")
            call_command("protect_signing_secrets", stdout=output)
        self.assertEqual(self.stored(endpoint)[0], "")
        self.assertNotIn("unchanged-at-the-receiver", output.getvalue())

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_missing_decryption_key_pauses_without_send_or_attempt_and_recovers(
        self, stream, validate
    ):
        endpoint = self.endpoint()
        event = Event.objects.create(endpoint=endpoint, event_type="test", payload={})
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"next": NEW}), WEBHOOK_SIGNING_ACTIVE_KEY_ID="next"
        ):
            deliver_event.run(str(event.pk))
        stream.assert_not_called()
        event.refresh_from_db()
        self.assertEqual(event.status, "pending")
        self.assertEqual(event.attempt_count, 0)
        self.assertFalse(event.attempts.exists())
        self.assertEqual(
            delivery_window_snapshot(project=self.project, days=1)["queue"]["blocked_credentials"],
            1,
        )
        event.next_attempt_at = None
        event.save(update_fields=["next_attempt_at"])
        response = Mock(status_code=200, headers={})
        response.iter_bytes.return_value = [b"ok"]
        stream.return_value.__enter__.return_value = response
        deliver_event.run(str(event.pk))
        event.refresh_from_db()
        self.assertEqual(event.status, "delivered")
        self.assertEqual(event.attempt_count, 1)

    def test_backfill_rejects_invalid_rows_before_mutating_valid_rows(self):
        with override_settings(
            WEBHOOK_SIGNING_WRITE_MODE="legacy", WEBHOOK_SIGNING_ALLOW_PLAINTEXT=True
        ):
            valid = self.endpoint("valid-receiver-key")
            invalid = self.endpoint("broken-receiver-key")
        # Simulate damaged storage without using the protected application API.
        with connection.cursor() as cursor:
            pk = Endpoint._meta.get_field("id").get_db_prep_value(invalid.pk, connection)
            cursor.execute(
                "UPDATE webhooks_endpoint SET signing_secret='', "
                "signing_secret_ciphertext='hs-signing:v1:missing:invalid' WHERE id=%s", [pk]
            )
        with self.assertRaises(CommandError):
            call_command("protect_signing_secrets", all_projects=True, execute=True,
                         stdout=io.StringIO())
        self.assertEqual(self.stored(valid), ("valid-receiver-key", ""))

    def test_encrypted_data_blocks_schema_rollback_and_missing_key_blocks_new_writes(self):
        import importlib

        from django.core.exceptions import ImproperlyConfigured
        from django.db.migrations.exceptions import IrreversibleError

        guard = importlib.import_module(
            "apps.webhooks.migrations.0007_endpoint_signing_ciphertext"
        ).require_safe_reverse
        guard(None, Mock(connection=connection))
        self.endpoint()
        with self.assertRaises(IrreversibleError):
            guard(None, Mock(connection=connection))
        before = Endpoint.objects.count()
        with override_settings(WEBHOOK_SIGNING_KEYS=""), self.assertRaises(ImproperlyConfigured):
            self.endpoint("cannot-be-persisted")
        self.assertEqual(Endpoint.objects.count(), before)

    def test_standard_key_rotation_keeps_protocol_and_legacy_columns_empty(self):
        """Wrapping-key maintenance must not block or downgrade opt-in receivers."""
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"old": OLD}), WEBHOOK_SIGNING_ACTIVE_KEY_ID="old"
        ):
            legacy = self.endpoint()
            standard = Endpoint.objects.create(
                project=self.project, name="Standard Receiver", url="https://example.com/webhook",
                signing_protocol=Endpoint.SigningProtocol.STANDARD_WEBHOOKS,
            )
            secret = standard.signing_secret
            old = standard.standard_signing_secret_ciphertext
        output = io.StringIO()
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"old": OLD, "next": NEW}),
            WEBHOOK_SIGNING_ACTIVE_KEY_ID="next",
        ):
            call_command("protect_signing_secrets", all_projects=True, execute=True, stdout=output)
            stats = json.loads(output.getvalue())
            self.assertEqual(stats["encrypted_rows"], 2)
            self.assertEqual(stats["invalid_rows"], 0)
            self.assertEqual(stats["rewrapped"], 2)
            self.assertNotIn(secret, output.getvalue())
            standard.refresh_from_db()
            legacy.refresh_from_db()
            self.assertEqual(standard.signing_secret, secret)
            self.assertNotEqual(standard.standard_signing_secret_ciphertext, old)
            self.assertIn(":next:", standard.standard_signing_secret_ciphertext)
            self.assertEqual(self.stored(standard), ("", ""))
            self.assertIn(":next:", legacy.signing_secret_ciphertext)
        with override_settings(
            WEBHOOK_SIGNING_KEYS=json.dumps({"next": NEW}),
            WEBHOOK_SIGNING_ACTIVE_KEY_ID="next",
            WEBHOOK_SIGNING_ALLOW_PLAINTEXT=False,
        ):
            call_command("protect_signing_secrets", stdout=io.StringIO())
            standard.refresh_from_db()
            self.assertEqual(standard.signing_secret, secret)

    def test_standard_key_schema_rollback_is_blocked(self):
        import importlib

        from django.apps import apps
        from django.db.migrations.exceptions import IrreversibleError

        guard = importlib.import_module(
            "apps.webhooks.migrations.0021_endpoint_signing_protocol"
        ).require_no_standard_destinations
        guard(apps, Mock(connection=connection))
        Endpoint.objects.create(
            project=self.project, name="Standard Receiver", url="https://example.com/webhook",
            signing_protocol=Endpoint.SigningProtocol.STANDARD_WEBHOOKS,
        )
        with self.assertRaises(IrreversibleError):
            guard(apps, Mock(connection=connection))
