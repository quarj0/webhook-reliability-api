"""Aggregate-only inventory on the exact 4552257 serving Django runtime.

No row values, payment/provider calls, delivery, account deletion, DDL or
broker mutation. A zero snapshot is NOT evidence that writers are stopped.
"""

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from time import monotonic

LEGACY_REVISION = "4552257e5bde3a27531fddf874589ad0f4b36532"
GO_ROLES = (
    "hookstride_prod_go_api",
    "hookstride_prod_go_worker",
    "hookstride_prod_go_legacy",
    "hookstride_prod_go_publisher",
)
# Exact deployed 4552257 models. Unknown/new statuses fail conservatively.
COUNTS = {
    "inactive_accounts": "SELECT count(*) FROM public.webhooks_account WHERE NOT is_active",
    "historical_users": "SELECT count(*) FROM public.auth_user",
    "inactive_users": "SELECT count(*) FROM public.auth_user WHERE NOT is_active",
    "active_accounts": "SELECT count(*) FROM public.webhooks_account WHERE is_active",
    "active_nonstaff_users": """SELECT count(*) FROM public.auth_user
        WHERE is_active AND NOT (is_staff OR is_superuser)""",
    "inactive_memberships": """SELECT count(*) FROM public.controlplane_accountmembership
        WHERE NOT is_active""",
    "active_memberships": """SELECT count(*) FROM public.controlplane_accountmembership
        WHERE is_active""",
    "active_projects": "SELECT count(*) FROM public.webhooks_project WHERE is_active",
    "active_api_keys": """SELECT count(*) FROM public.webhooks_apikey
        WHERE is_active AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())""",
    "active_sources": "SELECT count(*) FROM public.ingress_incomingsource WHERE is_active",
    "active_destinations": "SELECT count(*) FROM public.webhooks_endpoint WHERE is_active",
    "historical_events": "SELECT count(*) FROM public.webhooks_event",
    "funded_pending_events": "SELECT count(*) FROM public.webhooks_event WHERE status='pending'",
    "inflight_events": "SELECT count(*) FROM public.webhooks_event WHERE status='delivering'",
    "event_leases_or_pending_wakeups": """SELECT count(*) FROM public.webhooks_event
        WHERE delivery_lease_id IS NOT NULL OR delivery_lease_until IS NOT NULL
        OR delivery_publish_after IS NOT NULL OR (
            status NOT IN ('delivered','failed') AND next_attempt_at IS NOT NULL)""",
    "held_or_unknown_event_states": """SELECT count(*) FROM public.webhooks_event
        WHERE status NOT IN ('pending','delivering','delivered','failed')""",
    "historical_inbound_receipts": "SELECT count(*) FROM public.ingress_incomingreceipt",
    "active_forwarding_sessions": """SELECT count(*) FROM public.ingress_localforwardingsession
        WHERE revoked_at IS NULL AND expires_at > now()""",
    "unacknowledged_active_forwarding": """SELECT count(*)
        FROM public.ingress_localforwardingdelivery d
        JOIN public.ingress_localforwardingsession s ON d.session_id=s.id
        WHERE d.acknowledged_at IS NULL AND s.revoked_at IS NULL AND s.expires_at > now()""",
    "historical_subscriptions": "SELECT count(*) FROM public.controlplane_projectsubscription",
    "inactive_subscriptions": """SELECT count(*) FROM public.controlplane_projectsubscription
        WHERE status IN ('cancelled','inactive')""",
    "historical_subscription_events": "SELECT count(*) FROM public.controlplane_subscriptionevent",
    "historical_charge_rows": "SELECT count(*) FROM public.controlplane_billingrecord",
    "refunded_charge_rows": """SELECT count(*) FROM public.controlplane_billingrecord
        WHERE status='refunded'""",
    "historical_refund_rows": "SELECT count(*) FROM public.controlplane_billingrefund",
    "active_nonfree_subscriptions": """SELECT count(*) FROM public.controlplane_projectsubscription
        WHERE plan_code <> 'free' AND status NOT IN ('cancelled','inactive')""",
    "active_granted_credit_rows": """SELECT count(*) FROM public.controlplane_billingrecord
        WHERE credits_granted > 0 AND status='succeeded'""",
    "paid_successful_charge_rows": """SELECT count(*) FROM public.controlplane_billingrecord
        WHERE amount_minor > 0 AND status='succeeded'""",
    "pending_or_unknown_billing_rows": """SELECT count(*) FROM public.controlplane_billingrecord
        WHERE status NOT IN ('succeeded','failed','abandoned','refunded')""",
    "failed_or_abandoned_charge_rows": """SELECT count(*) FROM public.controlplane_billingrecord
        WHERE status IN ('failed','abandoned')""",
    "refunds_requiring_review": """SELECT count(*) FROM public.controlplane_billingrefund
        WHERE status <> 'processed' OR NOT reconciled
        OR requires_review OR NOT entitlement_adjusted""",
    "alert_outbox_pending_or_leased": """SELECT count(*) FROM public.alerts_failurealertoutbox
        WHERE status NOT IN ('sent','suppressed','exhausted')
        OR lease_id IS NOT NULL OR lease_until IS NOT NULL""",
    "support_tickets_open_or_unknown": """SELECT count(*) FROM public.support_supportticket
        WHERE status NOT IN ('resolved','closed')""",
    "support_outbox_pending": """SELECT count(*) FROM public.support_supportemailoutbox
        WHERE sent_at IS NULL AND failed_at IS NULL""",
    "go_schema_relations": """SELECT count(*) FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE n.nspname='hookstride_data'
        AND c.relkind IN ('r','p','S','v','m','f')""",
    "new_billing_schema_relations": """SELECT count(*) FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p')
        AND (c.relname LIKE 'billing_%' OR c.relname LIKE 'events_%'
             OR c.relname LIKE '%credithold%' OR c.relname LIKE '%credit_hold%'
             OR c.relname LIKE '%workspacegoallocation%')""",
    "other_database_sessions": """SELECT count(*) FROM pg_stat_activity
        WHERE datname=current_database() AND pid<>pg_backend_pid()
        AND backend_type='client backend'""",
}
REQUIRED_RELATIONS = (
    "alerts_failurealertoutbox",
    "auth_user",
    "controlplane_accountmembership",
    "controlplane_billingrecord",
    "controlplane_billingrefund",
    "controlplane_projectsubscription",
    "controlplane_subscriptionevent",
    "ingress_incomingreceipt",
    "ingress_incomingsource",
    "ingress_localforwardingdelivery",
    "ingress_localforwardingsession",
    "support_supportemailoutbox",
    "support_supportticket",
    "webhooks_account",
    "webhooks_apikey",
    "webhooks_endpoint",
    "webhooks_event",
    "webhooks_project",
)
REVIEW_COUNTS = (
    "active_accounts",
    "inactive_accounts",
    "historical_users",
    "inactive_users",
    "inactive_memberships",
    "historical_subscriptions",
    "inactive_subscriptions",
    "historical_subscription_events",
    "historical_charge_rows",
    "refunded_charge_rows",
    "historical_refund_rows",
    "active_nonstaff_users",
    "active_memberships",
    "active_projects",
    "active_sources",
    "active_api_keys",
    "active_destinations",
    "historical_inbound_receipts",
    "failed_or_abandoned_charge_rows",
)
OBLIGATION_COUNTS = (
    "funded_pending_events",
    "inflight_events",
    "event_leases_or_pending_wakeups",
    "held_or_unknown_event_states",
    "active_forwarding_sessions",
    "unacknowledged_active_forwarding",
    "active_nonfree_subscriptions",
    "paid_successful_charge_rows",
    "active_granted_credit_rows",
    "pending_or_unknown_billing_rows",
    "refunds_requiring_review",
    "alert_outbox_pending_or_leased",
    "support_tickets_open_or_unknown",
    "support_outbox_pending",
    "go_schema_relations",
    "new_billing_schema_relations",
)


def require(value):
    if not value:
        raise ValueError("Aggregate inventory refused")


def scalar(cursor, sql, args=None):
    cursor.execute(sql, args) if args is not None else cursor.execute(sql)
    row = cursor.fetchone()
    require(row is not None and len(row) == 1 and type(row[0]) is int and row[0] >= 0)
    return row[0]


def inventory_db(connection, atomic, expected_database):
    require(connection.vendor == "postgresql")
    with atomic(durable=True), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '10s'")
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
        # PostgreSQL errors rather than silently filtering rows if RLS would
        # apply to this session. It does not grant BYPASSRLS.
        cursor.execute("SET LOCAL row_security = off")
        cursor.execute("SELECT current_database(), current_setting('transaction_read_only')")
        require(cursor.fetchone() == (expected_database, "on"))
        require(connection.connection.pgconn.ssl_in_use)
        info = connection.connection.info
        require(info.dbname == expected_database and isinstance(info.host, str) and info.host)
        fingerprint = hashlib.sha256(
            json.dumps([info.host, info.port, info.dbname], separators=(",", ":")).encode()
        ).hexdigest()
        server_fingerprint = hashlib.sha256(
            json.dumps([info.host, info.port], separators=(",", ":")).encode()
        ).hexdigest()
        database_oid = scalar(
            cursor,
            "SELECT oid::bigint FROM pg_database WHERE datname=current_database()",
        )
        require(database_oid > 0)
        require(
            scalar(
                cursor,
                """SELECT count(*) FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p')
            AND c.relname=ANY(%s)""",
                (list(REQUIRED_RELATIONS),),
            )
            == len(REQUIRED_RELATIONS)
        )
        counts = {key: scalar(cursor, query) for key, query in COUNTS.items()}
        cursor.execute("""SELECT rolcreatedb, rolcreaterole, rolsuper, rolbypassrls
            FROM pg_roles WHERE rolname=current_user""")
        role = cursor.fetchone()
        require(role is not None and len(role) == 4 and all(type(x) is bool for x in role))
        roles = scalar(
            cursor,
            "SELECT count(*) FROM pg_roles WHERE rolname=ANY(%s)",
            (list(GO_ROLES),),
        )
        require(roles <= len(GO_ROLES))
        role_doc = dict(
            zip(
                ("can_create_database", "can_create_roles", "superuser", "bypass_rls"),
                role,
                strict=True,
            )
        )
        role_doc["cluster_existing_go_role_count"] = roles
        role_doc["provider_slot_or_cost_verified"] = False
        return (
            counts,
            {
                "database_fingerprint": fingerprint,
                "database_oid": database_oid,
                "server_fingerprint": server_fingerprint,
            },
            role_doc,
        )


def inventory_broker(client, queue_names, options):
    """Redis scalar reads only; no task payload, keys or broker credential output."""
    # The exact legacy runtime uses standard Redis transport; any override is
    # outside this narrow proof and must be privately reviewed, never guessed.
    require(not options and 0 < len(queue_names) <= 32)
    queues = set()
    for name in queue_names:
        require(isinstance(name, str) and 0 < len(name) <= 128 and name.isascii())
        require(all(32 <= ord(c) < 127 for c in name))
        base = name.encode("ascii")
        queues.update((base, *(base + b"\x06\x16" + str(p).encode() for p in (3, 6, 9))))
    require(client.ping() is True)
    end = monotonic() + 10
    result = {
        "configured_queue_names": len(queue_names),
        "queued_messages": 0,
        "unacked_messages_hash": 0,
        "unacked_messages_index": 0,
        "unknown_list_hash_or_zset_keys": 0,
    }

    def count(value):
        require(type(value) is int and value >= 0)
        return value

    for key in queues:
        require(monotonic() < end)
        result["queued_messages"] += count(client.llen(key))
    result["unacked_messages_hash"] = count(client.hlen(b"unacked"))
    result["unacked_messages_index"] = count(client.zcard(b"unacked_index"))
    cursor, seen = 0, set()
    # Bounded SCAN (not KEYS); never fetch values or output key names.
    for _ in range(64):
        require(monotonic() < end)
        cursor, keys = client.scan(cursor=cursor, count=100)
        require(type(cursor) is int and cursor >= 0)
        require(all(type(item) is bytes and len(item) <= 1024 for item in keys))
        seen.update(keys)
        require(len(seen) <= 4096)
        if cursor == 0:
            break
    else:
        raise ValueError("Broker key inventory incomplete")
    for key in seen - queues - {b"unacked", b"unacked_index"}:
        require(monotonic() < end)
        kind = client.type(key)
        require(kind in {b"none", b"string", b"list", b"hash", b"set", b"zset", b"stream"})
        if kind in {b"list", b"hash", b"zset", b"stream"}:
            result["unknown_list_hash_or_zset_keys"] += 1
    return result


def report(counts, db_pin, role, broker):
    require(set(counts) == set(COUNTS))
    require(all(type(v) is int and v >= 0 for v in counts.values()))
    broker_clear = all(
        broker[k] == 0
        for k in (
            "queued_messages",
            "unacked_messages_hash",
            "unacked_messages_index",
            "unknown_list_hash_or_zset_keys",
        )
    )
    return {
        "kind": "legacy-fresh-launch-obligation-inventory-only",
        "expected_legacy_revision": LEGACY_REVISION,
        **db_pin,
        "observed_at": datetime.now(UTC).isoformat(),
        "counts": counts,
        "database_role_metadata": role,
        "broker": broker,
        "database_obligations_clear": all(counts[k] == 0 for k in OBLIGATION_COUNTS),
        "broker_obligations_clear": broker_clear,
        "customer_owner_and_historical_callback_review_required": any(
            counts[k] for k in REVIEW_COUNTS
        ),
        "provider_settlements_require_independent_readonly_review": True,
        "writer_drain": "requires-independent-stopped-writer-and-worker-inspection",
        "authorizes_cutover": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args()
    try:
        require(args.confirm == "read-only-legacy-obligation-inventory-only")
        import os

        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        import django

        django.setup()
        import redis
        from django.conf import settings
        from django.db import connection, transaction

        from config.celery import app

        counts, db_pin, role = inventory_db(connection, transaction.atomic, args.expected_database)
        require(settings.CELERY_BROKER_URL.startswith(("redis://", "rediss://")))
        client = redis.Redis.from_url(
            settings.CELERY_BROKER_URL,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=False,
        )
        try:
            broker = inventory_broker(
                client, list(app.amqp.queues), app.conf.broker_transport_options
            )
        finally:
            client.close()
        print(json.dumps(report(counts, db_pin, role, broker), sort_keys=True))
    except Exception:  # noqa: BLE001 -- redact connection exceptions at CLI boundary
        # Suppress exception details: DB or Redis exception can expose DSN/host.
        print(
            "Read-only legacy aggregate inventory refused; no cutover authority.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
