"""Pinned Go target expiry/funding and durable transfer into billing's email outbox."""

import logging
from time import monotonic

import psycopg
from django.db import transaction

from apps.billing.credit_hold_notices import worker_evidence_ready as notification_ready
from apps.billing.models import CreditHoldExpiryNotice
from apps.webhooks.models import Account

logger = logging.getLogger(__name__)
BATCH = 500
NOTICE_BATCH = 100
# Keep the ordinary sweep and funded pass unchanged. Use spare time for
# at most two more batches of already-logically-expired payloads.
EXTRA_EXPIRY_BATCHES = 2
EXTRA_EXPIRY_BUDGET_SECONDS = 20


def _sweep_ids(target, *, expired):
    # Separate indexes and bounded passes: never traverse unrelated events.
    if expired:
        query = """
            SELECT id FROM hookstride_data.credit_holds
            WHERE state='held' AND expires_at<=clock_timestamp()
            ORDER BY expires_at,id LIMIT %s
        """
    else:
        query = """
            SELECT id FROM hookstride_data.credit_holds
            WHERE state='held' AND next_check_at<=clock_timestamp()
              AND expires_at>clock_timestamp()
            ORDER BY next_check_at,id LIMIT %s
        """
    return [row[0] for row in target.execute(query, (BATCH,)).fetchall()]


def _process_one(target, hold_id):
    with target.transaction():
        target.execute("SET LOCAL statement_timeout='5s'")
        row = target.execute("""
            SELECT expires_at<=clock_timestamp() FROM hookstride_data.credit_holds
            WHERE id=%s AND state='held'
        """, (hold_id,)).fetchone()
        if row is None:
            return
        if row[0]:
            target.execute("SELECT hookstride_data.expire_credit_hold(%s)", (hold_id,))
        else:
            funded = target.execute(
                "SELECT hookstride_data.fund_credit_hold(%s)", (hold_id,),
            ).fetchone()[0]
            if not funded:
                target.execute("""
                    UPDATE hookstride_data.credit_holds
                    SET next_check_at=clock_timestamp()+interval '60 seconds'
                    WHERE id IN (
                        SELECT id FROM hookstride_data.credit_holds
                        WHERE id=%s AND state='held' FOR UPDATE SKIP LOCKED
                    )
                """, (hold_id,))


def _transfer_notices(target, target_id):
    # A bucket uses time of expiry processing rather than claimed payload time.
    # Transfer only closed buckets, with margin for concurrent expiry transactions.
    rows = target.execute("""
        SELECT workspace_id,bucket FROM hookstride_data.credit_hold_expiry_notices
        WHERE notified_at IS NULL AND bucket<date_bin(interval '5 minutes',
            clock_timestamp()-interval '1 minute','2000-01-01'::timestamptz)
        ORDER BY bucket,workspace_id LIMIT %s
    """, (NOTICE_BATCH,)).fetchall()
    for workspace_id, bucket in rows:
        notice = target.execute("""
            SELECT expired_units,expired_routed_items
            FROM hookstride_data.credit_hold_expiry_notices
            WHERE workspace_id=%s AND bucket=%s AND notified_at IS NULL
        """, (workspace_id, bucket)).fetchone()
        if notice is None:
            continue
        # Do not hold the target database lock while taking an Account lock
        # in the source database: account erasure takes them in the opposite
        # order. The unique source outbox key handles crash/retry and the
        # closed-bucket compare fences any unexpected changed snapshot.
        with transaction.atomic():
            if Account.objects.select_for_update().filter(
                id=workspace_id, is_active=True,
            ).exists():
                outbox, _ = CreditHoldExpiryNotice.objects.get_or_create(
                    workspace_id=workspace_id, bucket=bucket, target_id=target_id,
                    defaults={
                        "expired_units": notice[0],
                        "expired_routed_items": notice[1],
                    },
                )
                if (outbox.expired_units, outbox.expired_routed_items) != notice:
                    raise RuntimeError("Credit hold expiry notice changed after publication")
        target.execute("""
            UPDATE hookstride_data.credit_hold_expiry_notices SET notified_at=clock_timestamp()
            WHERE workspace_id=%s AND bucket=%s AND notified_at IS NULL
              AND expired_units=%s AND expired_routed_items=%s
        """, (workspace_id, bucket, *notice))


def _cleanup(target):
    # Expired held polling events were never assigned an item/position, so
    # regular polling stream retention cannot reclaim them. Preserve compact
    # acceptance receipts as usual, but delete these payload-free history rows
    # and terminal group metadata under the project's history policy.
    target.execute("""
        DELETE FROM hookstride_data.events e USING (
            SELECT event.id FROM hookstride_data.events event
            JOIN hookstride_data.projects p ON p.id=event.project_id
            WHERE event.status='expired_for_credits'
              AND event.credit_hold_expires_at<
                  clock_timestamp()-make_interval(days=>p.log_retention_days)
              AND NOT EXISTS (SELECT 1 FROM hookstride_data.delivery_outbox o
                              WHERE o.event_id=event.id)
              AND NOT EXISTS (SELECT 1 FROM hookstride_data.polling_items i
                              WHERE i.event_id=event.id)
            ORDER BY event.credit_hold_expires_at,event.id LIMIT %s
        ) retired WHERE e.id=retired.id
    """, (BATCH,))
    target.execute("""
        DELETE FROM hookstride_data.credit_holds h USING (
            SELECT ch.id FROM hookstride_data.credit_holds ch
            JOIN hookstride_data.projects p ON p.id=ch.project_id
            WHERE ch.state<>'held' AND ch.finalized_at<
              clock_timestamp()-make_interval(days=>p.log_retention_days)
            ORDER BY ch.finalized_at,ch.id LIMIT %s
        ) retired WHERE h.id=retired.id
    """, (BATCH,))
    target.execute("""
        DELETE FROM hookstride_data.credit_hold_expiry_notices n USING (
            SELECT workspace_id,bucket FROM hookstride_data.credit_hold_expiry_notices
            WHERE notified_at<clock_timestamp()-interval '30 days'
            ORDER BY bucket,workspace_id LIMIT %s
        ) retired WHERE n.workspace_id=retired.workspace_id AND n.bucket=retired.bucket
    """, (NOTICE_BATCH,))


def _reconcile_batch(target, hold_ids, *, deadline=None):
    healthy = True
    for hold_id in hold_ids:
        if deadline is not None and monotonic() >= deadline:
            return healthy, False
        try:
            _process_one(target, hold_id)
        except psycopg.Error as exc:
            # Keep processing other tenants; a broken/stuck group never
            # makes accepting more unfunded events look healthy.
            logger.warning("Credit hold reconciliation failed (SQLSTATE %s)", exc.sqlstate)
            healthy = False
    return healthy, True


def run_credit_hold_sweep(target, target_id):
    deadline = monotonic() + EXTRA_EXPIRY_BUDGET_SECONDS
    expired = _sweep_ids(target, expired=True)
    expiry_healthy, _ = _reconcile_batch(target, expired)
    funding_healthy, _ = _reconcile_batch(target, _sweep_ids(target, expired=False))
    healthy = expiry_healthy and funding_healthy
    for _ in range(EXTRA_EXPIRY_BATCHES):
        if len(expired) < BATCH or not healthy or monotonic() >= deadline:
            break
        expired = _sweep_ids(target, expired=True)
        batch_healthy, completed = _reconcile_batch(target, expired, deadline=deadline)
        healthy = healthy and batch_healthy
        if not completed:
            break
    _transfer_notices(target, target_id)
    _cleanup(target)
    # Already accepted holds are always swept, even during a mail outage.
    # New holds require recent compatible sweeper and notifier leases globally.
    ready = healthy and notification_ready()
    target.execute("""
        UPDATE hookstride_data.credit_hold_runtime SET worker_until=
            CASE WHEN %s AND admission_contract_version=1
                 THEN clock_timestamp()+interval '180 seconds' ELSE NULL END
        WHERE singleton
    """, (ready,))
    contract_active = target.execute(
        "SELECT admission_contract_version=1 FROM hookstride_data.credit_hold_runtime "
        "WHERE singleton"
    ).fetchone()[0]
    if not (ready and contract_active):
        logger.warning(
            "Credit hold gates: reconciliation=%s notice_evidence=%s contract=%s",
            healthy, ready if healthy else "unchecked", contract_active,
        )
    return ready and contract_active
