from unittest.mock import Mock, patch

from django.test import TransactionTestCase

from apps.webhooks.models import Account, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event


class GeventWorkerDatabaseTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        account = Account.objects.create(name="Gevent", slug="gevent")
        project = Project.objects.create(
            account=account, name="Production", slug="production"
        )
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
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_delivery_releases_database_connection_before_outbound_wait(
        self,
        stream,
        close_connection,
        validate_url,
    ):
        order = []
        response = Mock(status_code=200, headers={})
        response.iter_bytes.return_value = [b"ok"]
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock(return_value=False)

        close_connection.side_effect = lambda: order.append("db-close")

        def open_stream(*args, **kwargs):
            order.append("http")
            return context

        stream.side_effect = open_stream

        deliver_event.run(str(self.event.id))

        close_connection.assert_called_once_with()
        stream.assert_called_once()
        self.assertEqual(order[:2], ["db-close", "http"])
