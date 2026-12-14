"""A real Celery worker with a local deterministic receiver for crash tests."""

from gevent import monkey

monkey.patch_all()

import os  # noqa: E402
import time  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import django  # noqa: E402

django.setup()

from config.celery import app  # noqa: E402


class ReceiverResponse:
    status_code = 204
    headers = {}

    def iter_bytes(self):
        if os.environ.get("DELIVERY_FIXTURE_BLOCK") == "1":
            time.sleep(120)
        return iter(())


@contextmanager
def receive(method, url, *, headers, **kwargs):
    with Path(os.environ["DELIVERY_FIXTURE_RECEIPTS"]).open("a") as file:
        file.write(headers["X-Webhook-Id"] + "\n")
    yield ReceiverResponse()


with (
    patch("apps.webhooks.tasks.validate_public_webhook_url"),
    patch("apps.webhooks.tasks.stream_delivery", side_effect=receive),
):
    app.worker_main([
        "worker", "-P", "gevent", "-c", "2", "--without-gossip", "--without-mingle",
        "--without-heartbeat", "-Q", os.environ["DELIVERY_FIXTURE_QUEUE"], "-l", "warning",
    ])
