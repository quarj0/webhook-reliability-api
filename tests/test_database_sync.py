import pytest

from scripts.ops import database_migration_check as checks
from scripts.ops import database_sync as sync


def test_sequence_advances_beyond_copied_ids():
    assert sync.next_sequence_value(12, True, 20, 1, 1, 100) == 21
    assert sync.next_sequence_value(25, False, 20, 1, 1, 100) == 25
    assert sync.next_sequence_value(1, False, None, 1, 1, 100) == 1
    with pytest.raises(checks.CheckFailed):
        sync.next_sequence_value(100, True, 99, 1, 1, 100)


def test_pg18_not_null_catalog_difference_is_normalized(monkeypatch):
    monkeypatch.setattr(checks, "integrity_definitions", lambda _: (
        [("table", "not_null", "NOT NULL id"), ("table", "pk", "PRIMARY KEY (id)")],
        [("table", "index", "index definition")], [],
    ))
    assert sync.normalized_integrity(None) == (
        [("table", "pk", "PRIMARY KEY (id)")],
        [("table", "index", "index definition")], [],
    )


@pytest.fixture
def endpoints(monkeypatch):
    ref = "abcdefghijklmnopqrst"
    source = {"host": "aws-0-eu-central-1.pooler.supabase.com",
              "user": "postgres." + ref, "dbname": "postgres"}
    target = {"host": "ep-recovery.c-8.eu-central-1.aws.neon.tech",
              "user": "owner", "dbname": "neondb"}
    monkeypatch.setenv("HOOKSTRIDE_SYNC_SOURCE_PROJECT", ref)
    monkeypatch.setenv("HOOKSTRIDE_SYNC_TARGET_HOST", target["host"])
    monkeypatch.setenv("HOOKSTRIDE_SYNC_TARGET_DATABASE", target["dbname"])
    monkeypatch.setattr(checks, "connection_parameters",
                        lambda name: dict(source if name == sync.SOURCE else target))
    return source, target


def test_endpoint_pinning(endpoints):
    _, target = endpoints
    assert sync.endpoints() == target


def test_wrong_target_rejected(endpoints):
    _, target = endpoints
    target["dbname"] = "another_database"
    with pytest.raises(checks.CheckFailed, match="pinned Neon"):
        sync.endpoints()


def test_wrong_source_rejected(endpoints):
    source, _ = endpoints
    source["user"] = "postgres.wrongproject"
    with pytest.raises(checks.CheckFailed, match="pinned Supabase"):
        sync.endpoints()


def test_write_requires_explicit_confirmation(endpoints, monkeypatch):
    monkeypatch.delenv("HOOKSTRIDE_SYNC_TARGET_DEDICATED", raising=False)
    with pytest.raises(checks.CheckFailed, match="dedicated recovery"):
        sync.refresh("apply")
