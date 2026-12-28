from unittest import skipUnless

from django.db import connection
from django.test import TestCase

from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


@skipUnless(connection.vendor == "postgresql", "native TOAST is PostgreSQL-only")
class NativePayloadCompressionTests(TestCase):
    def test_real_migration_and_roundtrip(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT 'lz4'=ANY(enumvals) FROM pg_catalog.pg_settings
                WHERE name='default_toast_compression'
            """)
            if not cursor.fetchone()[0]:
                cursor.execute("""
                    SELECT count(*) FROM pg_catalog.pg_attribute
                    WHERE (attrelid,attname) IN (
                        ('webhooks_event'::regclass,'payload'),
                        ('webhooks_deliveryattempt'::regclass,'request_body'),
                        ('webhooks_deliveryattempt'::regclass,'response_body'),
                        ('ingress_incomingmessage'::regclass,'payload')
                    ) AND attstorage='x' AND attcompression<>'l'
                """)
                self.assertEqual(cursor.fetchone()[0], 4)
                return
            cursor.execute("""
                SELECT count(*) FROM pg_catalog.pg_attribute
                WHERE (attrelid,attname) IN (
                    ('webhooks_event'::regclass,'payload'),
                    ('webhooks_deliveryattempt'::regclass,'request_body'),
                    ('webhooks_deliveryattempt'::regclass,'response_body'),
                    ('ingress_incomingmessage'::regclass,'payload')
                ) AND attcompression='l'
            """)
            self.assertEqual(cursor.fetchone()[0], 4)
        account = Account.objects.create(
            name="Native compression fixture", slug="native-compression-fixture",
        )
        project = Project.objects.create(account=account, name="Production", slug="production")
        endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://example.com/hooks")
        raw = "order.payment-receipt" * 8000
        payload = {"event": "invoice.created", "data": raw}
        event = Event.objects.create(
            endpoint=endpoint, event_type="invoice.created", payload=payload,
        )
        attempt = DeliveryAttempt.objects.create(event=event, attempt_number=1, request_body=raw)
        event.refresh_from_db()
        attempt.refresh_from_db()
        self.assertEqual(event.payload, payload)
        self.assertEqual(attempt.request_body, raw)
        with connection.cursor() as cursor:
            cursor.execute(
                 "SELECT pg_column_size(payload), octet_length(payload::text), "
                "pg_column_compression(payload) "
                "FROM webhooks_event WHERE id=%s", [event.pk],
            )
            compressed, logical, codec = cursor.fetchone()
        self.assertEqual(codec, "lz4")
        self.assertLess(compressed, logical // 4)
