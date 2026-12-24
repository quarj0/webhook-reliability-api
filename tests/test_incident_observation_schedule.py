"""Bounded, durable non-sending schedule for authoritative closed windows."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import pytest
from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.test import TestCase

from apps.alerts.incident_observations import observe_configured_incident_rule
from apps.alerts.incident_rules import locked_scope
from apps.alerts.incident_schedule import (
    CLAIM_SECONDS,
    RETRY_SECONDS,
    SETTLE_SECONDS,
    claim_next,
    finish_claim,
    first_complete_end,
    latest_closed_end,
    observe_due_incident_rules,
)
from apps.alerts.models import (
    AlertChannelDelivery,
    FailureAlertOutbox,
    FailureAlertRateWindow,
    IncidentAlertOccurrence,
    IncidentAlertRule,
    IncidentAlertState,
    RecoveryAlertOutbox,
)
from apps.webhooks.models import Account
from tests.test_incident_alert_rules import KIND, RULE, configured, fixture, start_after_now


class IncidentScheduleTests(TestCase):
    def setUp(self):
        self.client, self.project, self.destination, self.member, self.path = fixture("schedule")
        self.rule = configured(self.client, self.path)
        config = self.settings(
            GO_DASHBOARD_ORIGIN="http://go-private.example.test",
            GO_DASHBOARD_READ_TOKEN="whdr_" + "a" * 64,
        )
        config.enable()
        self.addCleanup(config.disable)
        self.seen = []

    def add_rule(self, kind, path=None, **fields):
        response = self.client.put(
            (path or self.path).replace(KIND, kind),
            {**RULE, **fields, "expected_revision": 0}, format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return IncidentAlertRule.objects.get(pk=response.data["rule"]["id"])

    def receipt(self, request, now, *, project=None, during_read=None, failures=9, p95=900000):
        project_id = request.headers["X-Hookstride-Project"]
        self.assertIn(request.url.path, {
            f"/internal/v2/history/destinations/{row.destination_id}/incident-observation/"
            for row in IncidentAlertRule.objects.filter(project_id=project_id)
        })
        self.assertTrue(request.headers["Authorization"].startswith("Bearer whdr_"))
        if project is not None:
            self.assertEqual(project_id, str(project.pk))
        self.seen.append((project_id, request.url.path))
        seconds = int(request.url.params["window_seconds"])
        end = latest_closed_end(now, seconds)
        self.assertEqual(request.url.params["end"], str(int(end.timestamp())))
        if during_read:
            during_read()
        return httpx.Response(
            200, headers={
                "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-History-V2": "1",
                "Cache-Control": "private, no-store",
            }, json={
                "project": project_id, "destination": request.url.path.split("/")[-3],
                "kind": "http_response_attempt_outcomes_v1",
                "window_start": (end-timedelta(seconds=seconds)).isoformat(),
                "window_end": end.isoformat(), "observed_at": now.isoformat(),
                "served_at": now.isoformat(), "observation_age_ms": 0,
                "complete": True, "reason": "complete",
                "http_responses": 10, "non_success_responses": failures,
                "receiver_timing_samples": 10, "receiver_p95_us": p95,
            },
        )

    def run_tick(self, now, handler=None):
        def read(request):
            return handler(request) if handler else self.receipt(request, now)

        with (
            patch("django.utils.timezone.now", return_value=now),
            httpx.Client(transport=httpx.MockTransport(read)) as transport,
            patch("apps.events.go_history._client", transport),
        ):
            observe_due_incident_rules()

    def assert_non_sending(self):
        for model in (
            FailureAlertOutbox, RecoveryAlertOutbox, AlertChannelDelivery, FailureAlertRateWindow,
        ):
            self.assertFalse(model.objects.exists())

    def test_schedule_registered_and_only_current_supported_rules_evaluated(self):
        self.assertEqual(
            settings.CELERY_BEAT_SCHEDULE["observe-configured-incident-rules"]["task"],
            "apps.alerts.incident_schedule.observe_due_incident_rules",
        )
        self.assertIn("apps.alerts.incident_schedule", settings.CELERY_IMPORTS)
        latency = self.add_rule(
            "receiver_p95_ms", enter_threshold=800, exit_threshold=300,
        )
        backlog = self.add_rule("backlog_depth")
        disabled = self.add_rule("backlog_age_seconds", enabled=False)
        end = start_after_now()
        now = end+timedelta(seconds=SETTLE_SECONDS+1)
        self.run_tick(now)
        self.assertEqual(len(self.seen), 2)
        self.assertFalse(IncidentAlertOccurrence.objects.exists())
        for rule in (self.rule, latency):
            self.assertEqual(IncidentAlertState.objects.get(rule=rule).last_window_end, end)
            rule.refresh_from_db()
            self.assertIsNone(rule.observation_claim)
            self.assertEqual(rule.observation_due_at, end+timedelta(seconds=60+SETTLE_SECONDS))
        self.run_tick(now)
        self.assertEqual(len(self.seen), 2)
        next_now = now+timedelta(minutes=1)
        self.run_tick(next_now)
        self.run_tick(next_now)
        self.assertEqual(len(self.seen), 4)
        self.assertEqual(
            set(IncidentAlertOccurrence.objects.values_list("rule_id", "phase", "observed_value")),
            {(self.rule.pk, "opened", 9000), (latency.pk, "opened", 900)},
        )
        low_now = next_now+timedelta(minutes=1)
        self.run_tick(low_now, lambda r: self.receipt(r, low_now, failures=0, p95=100000))
        self.assertEqual(IncidentAlertOccurrence.objects.count(), 2)
        final_now = low_now+timedelta(minutes=1)
        self.run_tick(final_now, lambda r: self.receipt(r, final_now, failures=0, p95=100000))
        self.run_tick(final_now)
        self.assertEqual(len(self.seen), 8)
        self.assertEqual(
            set(IncidentAlertOccurrence.objects.filter(phase="closed").values_list(
                "rule_id", "observed_value",
            )), {(self.rule.pk, 0), (latency.pk, 100)},
        )
        for rule in (backlog, disabled):
            self.assertIsNone(IncidentAlertState.objects.get(rule=rule).last_window_end)
        self.assert_non_sending()

    def test_no_preconfiguration_window_and_no_claim_for_foreign_or_inactive_destination(self):
        now = self.rule.updated_at+timedelta(seconds=1)
        self.run_tick(now)
        self.assertFalse(self.seen)
        self.rule.refresh_from_db()
        self.assertEqual(
            self.rule.observation_due_at,
            first_complete_end(self.rule.updated_at, 60)+timedelta(seconds=SETTLE_SECONDS),
        )
        later = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        self.destination.is_active = False
        self.destination.save(update_fields=["is_active"])
        self.run_tick(later)
        self.assertFalse(self.seen)
        self.destination.is_active = True
        self.destination.save(update_fields=["is_active"])
        other_client, _, other_destination, _, other_path = fixture("foreign-schedule")
        other_rule = configured(other_client, other_path)
        IncidentAlertRule.objects.filter(pk=other_rule.pk).update(destination=self.destination)
        # Corrupt rule points to a destination outside its own project; the
        # scheduler's exact primary-key check must not send an observation request.
        self.run_tick(later)
        self.assertFalse(self.seen)
        self.run_tick(later+timedelta(minutes=1))
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(self.seen[0][0], str(self.project.pk))
        self.assertNotEqual(other_destination.project_id, self.project.pk)
        self.assertIsNone(IncidentAlertState.objects.get(rule=other_rule).last_window_end)

    def test_oldest_due_retry_moves_forward_and_another_tenant_progresses(self):
        client, project, _, _, path = fixture("schedule-peer")
        peer = configured(client, path)
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        IncidentAlertRule.objects.filter(pk=self.rule.pk).update(
            observation_due_at=now-timedelta(seconds=10),
        )
        IncidentAlertRule.objects.filter(pk=peer.pk).update(
            observation_due_at=now-timedelta(seconds=5),
        )
        def unavailable(request):
            self.assertEqual(request.headers["X-Hookstride-Project"], str(self.project.pk))
            self.seen.append((str(self.project.pk), request.url.path))
            return httpx.Response(503)
        with patch("apps.alerts.incident_schedule.MAX_RULES_PER_TICK", 1):
            self.run_tick(now, unavailable)
            self.rule.refresh_from_db()
            self.assertEqual(self.rule.observation_due_at, now+timedelta(seconds=RETRY_SECONDS))
            self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
            self.run_tick(now, lambda r: self.receipt(r, now, project=project))
            self.assertEqual(len(self.seen), 2)
            retry_now = now+timedelta(seconds=RETRY_SECONDS)
            self.run_tick(retry_now)
        self.assertEqual(len(self.seen), 3)
        self.assertFalse(IncidentAlertOccurrence.objects.exists())
        self.assert_non_sending()

    def test_replaced_claim_and_rule_revision_changed_during_read_cannot_mutate(self):
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        old = claim_next(now)
        self.assertIsNotNone(old.token)
        later = now+timedelta(seconds=CLAIM_SECONDS+1)
        live = claim_next(later)
        self.assertNotEqual(old.token, live.token)
        finish_claim(old, later)
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.observation_claim, live.token)
        with (
            patch("django.utils.timezone.now", return_value=later),
            patch("apps.alerts.incident_observations._read") as read,
        ):
            self.assertIsNone(observe_configured_incident_rule(
                self.rule.pk, scheduler_claim=(old.token, old.revision),
            ))
            read.assert_not_called()

        def change_rule():
            response = self.client.put(
                self.path, {**RULE, "enter_threshold": 9000, "expected_revision": 1},
                format="json",
            )
            self.assertEqual(response.status_code, 200, response.data)

        with (
            patch("django.utils.timezone.now", return_value=later),
            httpx.Client(transport=httpx.MockTransport(
                lambda r: self.receipt(r, later, during_read=change_rule),
            )) as transport,
            patch("apps.events.go_history._client", transport),
        ):
            self.assertIsNone(observe_configured_incident_rule(
                self.rule.pk, scheduler_claim=(live.token, live.revision),
            ))
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.revision, 2)
        self.assertIsNone(self.rule.observation_claim)
        finish_claim(live, later)
        self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
        self.assert_non_sending()

    def test_lock_wait_rechecks_live_claim_and_receipt_freshness_under_rule_lock(self):
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        for delay in (16, CLAIM_SECONDS+1):
            with self.subTest(delay=delay):
                IncidentAlertRule.objects.filter(pk=self.rule.pk).update(
                    observation_due_at=now, observation_claim=None,
                )
                claim = claim_next(now)
                clock = [now]

                def delayed_scope(*, clock=clock, delay=delay, **scope):
                    result = locked_scope(**scope)
                    clock[0] += timedelta(seconds=delay)
                    return result

                with (
                    patch("django.utils.timezone.now", side_effect=lambda clock=clock: clock[0]),
                    patch("apps.alerts.incident_rules.locked_scope", side_effect=delayed_scope),
                    httpx.Client(transport=httpx.MockTransport(
                        lambda r: self.receipt(r, now),
                    )) as transport,
                    patch("apps.events.go_history._client", transport),
                ):
                    observe_configured_incident_rule(
                        self.rule.pk, scheduler_claim=(claim.token, claim.revision),
                    )
                self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
                self.assert_non_sending()

    def test_finalize_cannot_clear_claim_which_expired_during_lock_wait(self):
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        claim = claim_next(now)
        after_expiry = now+timedelta(seconds=CLAIM_SECONDS+1)
        with patch("django.utils.timezone.now", return_value=after_expiry):
            finish_claim(claim, now)
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.observation_claim, claim.token)
        self.assertEqual(self.rule.observation_due_at, now+timedelta(seconds=CLAIM_SECONDS))

    def test_slow_private_receipt_and_tick_deadline_do_not_advance_or_start_extra_work(self):
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        claim = claim_next(now)
        slow_clock = SimpleNamespace(monotonic=Mock(side_effect=[0, 6]))
        with (
            patch("django.utils.timezone.now", return_value=now),
            patch("apps.alerts.incident_observations.time", slow_clock),
            httpx.Client(transport=httpx.MockTransport(
                lambda r: self.receipt(r, now),
            )) as transport,
            patch("apps.events.go_history._client", transport),
        ):
            self.assertIsNone(observe_configured_incident_rule(
                self.rule.pk, scheduler_claim=(claim.token, claim.revision),
            ))
        self.assertEqual(len(self.seen), 1)
        self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
        finish_claim(claim, now)
        with (
            patch("apps.alerts.incident_schedule.time", SimpleNamespace(
                monotonic=Mock(side_effect=[0, 9]),
            )),
            patch("apps.alerts.incident_schedule.claim_next") as claim_read,
        ):
            observe_due_incident_rules()
            claim_read.assert_not_called()
        self.assert_non_sending()

    def test_claim_replaced_during_private_read_rejects_stale_observation_not_rule(self):
        now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
        original = claim_next(now)
        def replace_claim():
            IncidentAlertRule.objects.filter(pk=self.rule.pk).update(observation_due_at=now)
            replacement = claim_next(now)
            self.assertNotEqual(original.token, replacement.token)
        with (
            patch("django.utils.timezone.now", return_value=now),
            httpx.Client(transport=httpx.MockTransport(
                lambda r: self.receipt(r, now, during_read=replace_claim),
            )) as transport,
            patch("apps.events.go_history._client", transport),
        ):
            self.assertIsNone(observe_configured_incident_rule(
                self.rule.pk, scheduler_claim=(original.token, original.revision),
            ))
        self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
        self.assert_non_sending()


@pytest.mark.django_db(transaction=True)
def test_concurrent_scheduler_claims_one_rule_once_and_reclaims_after_expiry():
    if connection.vendor != "postgresql":
        pytest.skip("Real row lock and skip-locked scheduler proof requires PostgreSQL.")
    client, _, _, _, path = fixture("concurrent-schedule")
    rule = configured(client, path)
    now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
    barrier = Barrier(2)

    def worker():
        close_old_connections()
        try:
            barrier.wait(timeout=5)
            return claim_next(now)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        claims = [future.result(timeout=10) for future in futures]
    (claim,) = [claim for claim in claims if claim is not None]
    assert claim.rule_id == rule.pk and claim.token is not None
    later = now+timedelta(seconds=CLAIM_SECONDS+1)
    replacement = claim_next(later)
    assert replacement.token != claim.token
    finish_claim(claim, later)
    assert IncidentAlertRule.objects.get(pk=rule.pk).observation_claim == replacement.token


@pytest.mark.django_db(transaction=True)
def test_legacy_insert_default_and_network_read_without_transaction():
    """Older rule writers lack schedule columns, and no DB lock spans Go I/O."""
    from uuid import uuid4

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL database defaults and transaction proof required.")
    client, project, _, _, path = fixture("legacy-schedule")
    configured_rule = configured(client, path)
    legacy_rule_id = uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO alerts_incidentalertrule
                (id, project_id, destination_id, owner_id, kind, revision, enabled,
                 enter_threshold, exit_threshold, window_seconds, min_samples,
                 open_windows, close_windows, updated_at)
            SELECT %s, project_id, destination_id, owner_id, 'receiver_p95_ms',
                   revision, enabled, 800, 300, window_seconds, min_samples,
                   open_windows, close_windows, updated_at
            FROM alerts_incidentalertrule WHERE id = %s
            """, [legacy_rule_id, configured_rule.pk],
        )
    legacy_rule = IncidentAlertRule.objects.get(pk=legacy_rule_id)
    assert legacy_rule.observation_due_at is not None and legacy_rule.observation_claim is None
    # Keep this proof on the originally authorized rule; legacy inserts still
    # need the usual configured scope, never a default external opt-in.
    legacy_rule.delete()
    now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)

    def read(request):
        assert not connection.in_atomic_block
        assert request.headers["X-Hookstride-Project"] == str(project.pk)
        return httpx.Response(503)

    with (
        patch("django.utils.timezone.now", return_value=now),
        patch("django.conf.settings.GO_DASHBOARD_ORIGIN", "https://go-private.example.test"),
        patch("django.conf.settings.GO_DASHBOARD_READ_TOKEN", "whdr_"+"a"*64),
        httpx.Client(transport=httpx.MockTransport(read)) as transport,
        patch("apps.events.go_history._client", transport),
        patch.object(transport, "stream", wraps=transport.stream) as stream,
    ):
        observe_due_incident_rules()
        stream.assert_called_once()
    assert not IncidentAlertOccurrence.objects.exists()
    assert not FailureAlertRateWindow.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("delay", [16, CLAIM_SECONDS+1])
def test_actual_postgresql_scope_lock_wait_fences_stale_claim_or_receipt(delay):
    """Proof of real row-lock wait; advance a deterministic app clock under contention."""
    if connection.vendor != "postgresql":
        pytest.skip("Actual PostgreSQL row-lock wait required.")
    client, project, destination, _, path = fixture("lock-wait-schedule")
    rule = configured(client, path)
    now = start_after_now()+timedelta(seconds=SETTLE_SECONDS+1)
    claim = claim_next(now)
    clock = [now]
    read_ready = Event()
    lock_held = Event()
    backend = []

    def read(request):
        assert request.headers["X-Hookstride-Project"] == str(project.pk)
        read_ready.set()
        assert lock_held.wait(timeout=5)
        end = latest_closed_end(now, 60)
        return httpx.Response(200, headers={
            "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-History-V2": "1",
            "Cache-Control": "private, no-store",
        }, json={
            "project": str(project.pk), "destination": str(destination.pk),
            "kind": "http_response_attempt_outcomes_v1",
            "window_start": (end-timedelta(seconds=60)).isoformat(),
            "window_end": end.isoformat(), "observed_at": now.isoformat(),
            "served_at": now.isoformat(), "observation_age_ms": 0,
            "complete": True, "reason": "complete", "http_responses": 10,
            "non_success_responses": 9, "receiver_timing_samples": 10, "receiver_p95_us": 900000,
        })

    def worker():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend.append(cursor.fetchone()[0])
            return observe_configured_incident_rule(
                rule.pk, scheduler_claim=(claim.token, claim.revision),
            )
        finally:
            close_old_connections()

    with (
        patch("django.utils.timezone.now", side_effect=lambda: clock[0]),
        patch("django.conf.settings.GO_DASHBOARD_ORIGIN", "https://go-private.example.test"),
        patch("django.conf.settings.GO_DASHBOARD_READ_TOKEN", "whdr_"+"a"*64),
        httpx.Client(transport=httpx.MockTransport(read)) as transport,
        patch("apps.events.go_history._client", transport),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = pool.submit(worker)
        assert read_ready.wait(timeout=5)
        with transaction.atomic():
            Account.objects.select_for_update().get(pk=project.account_id)
            lock_held.set()
            # The adapter already completed its unlocked private request before
            # the evaluator waits for this real PostgreSQL account lock.
            cutoff = time.monotonic()+5
            waiting = False
            while time.monotonic() < cutoff:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_stat_clear_snapshot()")
                    cursor.execute(
                        "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", backend,
                    )
                    row = cursor.fetchone()
                if row == ("Lock",):
                    waiting = True
                    break
                time.sleep(.02)
            assert waiting and not future.done()
            clock[0] += timedelta(seconds=delay)
        assert future.result(timeout=5) is None

    assert IncidentAlertState.objects.get(rule=rule).last_window_end is None
    for model in (
        IncidentAlertOccurrence, FailureAlertOutbox, RecoveryAlertOutbox,
        AlertChannelDelivery, FailureAlertRateWindow,
    ):
        assert not model.objects.exists()
