import uuid
from datetime import timedelta
from unittest.mock import Mock, call, patch

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.webhooks.models import (
    Account,
    DeliveryAttempt,
    DjangoDeliveryHold,
    Endpoint,
    Event,
    Project,
    UsageMonthly,
)
from apps.webhooks.tasks import deliver_event, reconcile_delivery_queue


def add_event(workspace, name):
    project = Project.objects.create(account=workspace, slug=name, name=name)
    endpoint = Endpoint.objects.create(
        project=project, name=name, url="https://example.test/hooks/",
    )
    event = Event.objects.create(
        endpoint=endpoint, event_type="support.example", payload={"a": 1},
        next_attempt_at=timezone.now() - timedelta(seconds=10),
    )
    return event


@pytest.mark.django_db
def test_hold_keeps_due_and_interrupted_work_without_a_lease_or_attempt():
    workspace = Account.objects.create(slug="held", name="Held")
    other = Account.objects.create(slug="other", name="Other")
    newly_due = add_event(workspace, "new")
    interrupted = add_event(workspace, "interrupted")
    other_event = add_event(other, "other")
    interrupted.status = Event.Status.DELIVERING
    interrupted.delivery_lease_until = timezone.now() - timedelta(seconds=1)
    interrupted.delivery_lease_id = uuid.uuid4()
    interrupted.attempt_count = 1
    interrupted.save(
        update_fields=["status", "delivery_lease_until", "delivery_lease_id", "attempt_count"],
    )
    hold = DjangoDeliveryHold.objects.create(workspace=workspace)
    before = list(Event.objects.order_by("pk").values())

    with (
        patch("apps.webhooks.tasks.stream_delivery") as stream,
        patch("apps.webhooks.tasks.deliver_event.apply_async") as publish,
    ):
        # A task already queued before the hold cannot acquire a new lease.
        deliver_event.run(str(newly_due.pk))
        deliver_event.run(str(interrupted.pk))
        stream.assert_not_called()
        assert before == list(Event.objects.order_by("pk").values())
        assert not UsageMonthly.objects.exists()
        assert not DeliveryAttempt.objects.exists()
        assert reconcile_delivery_queue.run() == 1
        publish.assert_called_once()
        assert publish.call_args.kwargs["args"] == (str(other_event.pk),)

        publish.reset_mock()
        hold.delete()
        assert reconcile_delivery_queue.run() == 2
        assert {c.kwargs["args"] for c in publish.call_args_list} == {
            (str(newly_due.pk),), (str(interrupted.pk),),
        }


@pytest.mark.django_db
def test_destination_hold_is_exact_and_removal_recovers_the_same_event():
    workspace = Account.objects.create(slug="held", name="Held")
    event = add_event(workspace, "pending")
    peer = add_event(workspace, "peer")
    lease = DjangoDeliveryHold.objects.create(endpoint=event.endpoint)
    content = Mock(status_code=200, headers={})
    content.iter_bytes.return_value = [b"ok"]

    with (
        patch("apps.webhooks.tasks.stream_delivery") as stream,
        patch("apps.webhooks.tasks.validate_public_webhook_url"),
        patch("apps.webhooks.tasks.deliver_event.apply_async") as publish,
    ):
        stream.return_value.__enter__.return_value = content
        deliver_event.run(str(event.pk))
        stream.assert_not_called()
        assert reconcile_delivery_queue.run() == 1
        assert publish.call_args == call(
            args=(str(peer.pk),), producer=publish.call_args.kwargs["producer"], retry=False,
        )

        lease.delete()
        deliver_event.run(str(event.pk))

    event.refresh_from_db()
    assert event.status == Event.Status.DELIVERED
    assert event.attempt_count == 1
    assert DeliveryAttempt.objects.get(event=event).attempt_number == 1
    assert event.endpoint.is_active and workspace.is_active


@pytest.mark.django_db
def test_django_delivery_hold_requires_one_unique_scope():
    workspace = Account.objects.create(slug="held", name="Held")
    event = add_event(workspace, "pending")

    for fields in ({}, {"workspace": workspace, "endpoint": event.endpoint}):
        with pytest.raises(IntegrityError), transaction.atomic():
            DjangoDeliveryHold.objects.create(**fields)

    DjangoDeliveryHold.objects.create(workspace=workspace)
    with pytest.raises(IntegrityError), transaction.atomic():
        DjangoDeliveryHold.objects.create(workspace=workspace)


@pytest.mark.parametrize("scope_kind", ["workspace", "endpoint"])
@pytest.mark.django_db(transaction=True)
def test_uncommitted_hold_fences_concurrent_lease_claim(scope_kind):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event as ThreadEvent
    from time import monotonic, sleep

    from django.db import close_old_connections, connection, connections

    from apps.webhooks.delivery_holds import acquire_runtime_hold_scope

    if connection.vendor != "postgresql":
        pytest.skip("requires PostgreSQL transaction-scoped advisory locks")
    workspace = Account.objects.create(slug="publish-held", name="Held")
    event = add_event(workspace, "pending")
    entered = ThreadEvent()
    worker_pid = []

    def acquire(event_id):
        connection.ensure_connection()
        worker_pid.append(connection.connection.info.backend_pid)
        entered.set()
        return acquire_runtime_hold_scope(event_id)

    def claim():
        close_old_connections()
        try:
            deliver_event.run(str(event.pk))
        finally:
            connections.close_all()

    fields = {"workspace": workspace} if scope_kind == "workspace" else {"endpoint": event.endpoint}
    with (
        ThreadPoolExecutor(max_workers=1) as executor,
        patch("apps.webhooks.tasks.acquire_runtime_hold_scope", side_effect=acquire),
        patch("apps.webhooks.tasks.stream_delivery") as stream,
    ):
        with transaction.atomic():
            DjangoDeliveryHold.objects.create(**fields)
            pending = executor.submit(claim)
            assert entered.wait(5), "worker did not begin the claim"
            # Prove the worker actually reached the advisory-lock wait,
            # rather than relying on scheduling or slow DB connection startup.
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while True:
                    cursor.execute(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE pid=%s AND locktype='advisory' AND NOT granted)",
                        worker_pid,
                    )
                    if cursor.fetchone()[0]:
                        break
                    assert not pending.done(), "worker finished before hold committed"
                    assert monotonic() < deadline, "worker did not wait for publication"
                    sleep(0.01)
        pending.result(timeout=5)
        stream.assert_not_called()
    event.refresh_from_db()
    assert event.status == Event.Status.PENDING
    assert event.delivery_lease_id is None
    assert event.attempt_count == 0
    assert not DeliveryAttempt.objects.filter(event=event).exists()
