"""Hermetic scalar-only and legacy aggregate preflight tests."""

from contextlib import nullcontext
from types import SimpleNamespace

import fresh_legacy_obligation_inventory as preflight
import pytest


class Broker:
    def __init__(self, extra=None, queued=0, unacked=0, cursor=0):
        self.extra = extra or {}
        self.queued = queued
        self.unacked = unacked
        self.cursor = cursor

    def ping(self):
        return True

    def llen(self, key):
        assert key in {
            b"celery",
            b"celery\x06\x163",
            b"celery\x06\x166",
            b"celery\x06\x169",
        }
        return self.queued if key == b"celery\x06\x163" else 0

    def hlen(self, key):
        assert key == b"unacked"
        return self.unacked

    def zcard(self, key):
        assert key == b"unacked_index"
        return self.unacked

    def scan(self, cursor, count):
        return self.cursor, list(self.extra)

    def type(self, key):
        return self.extra[key]


@pytest.mark.parametrize("kind", ["none", "queue", "unacked", "unknown", "stream"])
def test_broker_aggregate_only(kind):
    broker = Broker(
        extra={b"unknown": b"list" if kind == "unknown" else b"stream"}
        if kind in {"unknown", "stream"}
        else {},
        queued=int(kind == "queue"),
        unacked=int(kind == "unacked"),
    )
    result = preflight.inventory_broker(broker, ["celery"], {})
    counts = dict.fromkeys(preflight.COUNTS, 0)
    evidence = preflight.report(counts, {}, {}, result)
    assert evidence["broker_obligations_clear"] is (kind == "none")
    assert evidence["authorizes_cutover"] is False
    assert evidence["writer_drain"].startswith("requires-independent")
    assert (
        b"unknown" not in str(result).encode()
        or "unknown_list_hash_or_zset_keys" in result
    )


def test_broker_refuses_unknown_transport_or_unbounded_scan():
    with pytest.raises(ValueError):
        preflight.inventory_broker(Broker(), ["celery"], {"global_keyprefix": "custom"})
    with pytest.raises(ValueError):
        preflight.inventory_broker(Broker(cursor=1), ["celery"], {})
    with pytest.raises(ValueError):
        preflight.inventory_broker(Broker(), ["bad\x00"], {})


def test_positive_obligations_and_internal_account_are_not_confused():
    broker = preflight.inventory_broker(Broker(), ["celery"], {})
    for field in preflight.OBLIGATION_COUNTS:
        counts = dict.fromkeys(preflight.COUNTS, 0)
        counts[field] = 1
        assert (
            preflight.report(counts, {}, {}, broker)["database_obligations_clear"]
            is False
        )
    counts = dict.fromkeys(preflight.COUNTS, 0)
    counts["active_accounts"] = 1
    result = preflight.report(counts, {}, {}, broker)
    assert result["database_obligations_clear"] is True
    assert result["customer_owner_and_historical_callback_review_required"] is True
    assert result["provider_settlements_require_independent_readonly_review"] is True
    assert result["authorizes_cutover"] is False


class Cursor:
    def __init__(self, expected, tls=True):
        self.expected = expected
        self.tls = tls
        self.command = None
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, args=None):
        self.command = sql
        self.calls.append(sql)
        assert sql.startswith(("SELECT", "SET TRANSACTION", "SET LOCAL"))

    def fetchone(self):
        if "current_setting" in self.command:
            return self.expected, "on"
        if "rolcreatedb" in self.command:
            return False, False, False, False
        if "oid::bigint" in self.command:
            return (123,)
        return (0,)


@pytest.mark.parametrize("bad", ["none", "wrong-db", "no-tls"])
def test_db_inventory_requires_readonly_correct_tls_pin(bad):
    cursor = Cursor("wrong" if bad == "wrong-db" else "legacy")
    db = SimpleNamespace(
        vendor="postgresql",
        cursor=lambda: cursor,
        connection=SimpleNamespace(
            pgconn=SimpleNamespace(ssl_in_use=bad != "no-tls"),
            info=SimpleNamespace(host="localhost", port=5432, dbname="legacy"),
        ),
    )
    if bad == "none":
        counts, pin, roles = preflight.inventory_db(
            db, lambda **_: nullcontext(), "legacy"
        )
        assert len(counts) == len(preflight.COUNTS) and pin["database_oid"] == 123
        assert (
            not roles["can_create_roles"]
            and not roles["provider_slot_or_cost_verified"]
        )
    else:
        with pytest.raises(ValueError):
            preflight.inventory_db(db, lambda **_: nullcontext(), "legacy")
        assert len(cursor.calls) == 5
    assert (
        cursor.calls[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    )
