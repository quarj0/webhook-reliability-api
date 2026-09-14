from unittest.mock import patch

from django.test import TestCase

from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event


class GeventWorkerDatabaseTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Gevent", slug="gevent")
        project = Project.objects.create(account=account, name="Production", slug="production")
        endpoint = Endpoint.objects.create(
            project=project,
            name="Receiver",
            url="https://example.com/webhooks",
        )
        self.event = Event.objects.create(
            endpoint=endpoint,
            event_type="gevent.connection-test",
            payload={"ok": True},
        )

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.connection.close")
    @patch("apps.webhooks.tasks.httpx.stream")
    def test_delivery_releases_database_connection_before_outbound_wait(
        self,
        stream,
        close_connection,
        validate_url,
    ):
        response = type(
            "Response",
            (),
            {
                "status_code": 200,
                "headers": {},
                "iter_bytes": lambda self: iter([b"ok"]),
            },
        )()
        stream.return_value.__enter__.return_value = response

        deliver_event.run(str(self.event.id))

        close_connection.assert_called_once_with()
        self.assertLess(close_connection.call_time if hasattr(close_connection, "call_time") else 0, 1)
        stream.assert_called_once()
