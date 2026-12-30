import os
import time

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


def test_local_retention_preserves_unverified_and_recent_archives(tmp_path, monkeypatch):
    now = time.time()

    def make(index, days):
        path = tmp_path / f"20261101T000000Z-{index:032x}.dump.age"
        path.write_bytes(b"age-encryption.org/v1\nfixture")
        os.utime(path, (now - days * 86400, now - days * 86400))
        return path

    old = make(1, 8)
    missing = make(2, 8)
    mismatch = make(3, 8)
    recent = make(4, 6)
    latest = make(5, 9)
    other = tmp_path / "other.dump.age"
    other.write_bytes(b"unrelated")
    link = tmp_path / f"20261101T000000Z-{6:032x}.dump.age"
    link.symlink_to(old)

    def fetch(path):
        if path.name == missing.name:
            raise checks.CheckFailed("Missing remote")
        path.write_bytes(
            b"different" if path.name == mismatch.name else old.read_bytes()
        )

    # Capture the bytes before pruning, irrespective of directory iteration order.
    contents = old.read_bytes()

    def remote_fetch(path):
        if path.name == old.name:
            path.write_bytes(contents)
        elif path.name == mismatch.name:
            path.write_bytes(b"different")
        else:
            fetch(path)

    monkeypatch.setattr(sync.archive, "fetch", remote_fetch)
    result = sync.prune_local_archives(tmp_path, latest.name, now=now)
    assert result == {"retention_days": 7, "removed": 1, "retained_unverified": 2}
    assert not old.exists()
    assert all(p.exists() for p in (missing, mismatch, recent, latest, other))
    assert link.is_symlink()


def test_daily_failure_does_not_prune(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "refresh", lambda _: {"committed": True})

    def fail(_):
        raise checks.CheckFailed("Upload failed")

    monkeypatch.setattr(sync.archive, "backup", fail)
    monkeypatch.setattr(sync, "prune_local_archives",
                        lambda *_: pytest.fail("Cleanup must not run"))
    with pytest.raises(checks.CheckFailed, match="Upload failed"):
        sync.daily(tmp_path)


def test_daily_cleanup_follows_verified_upload(tmp_path, monkeypatch):
    calls = []
    name = "20261101T000000Z-" + "a" * 32 + ".dump.age"

    def refresh(mode):
        calls.append(mode)
        return {"committed": True}

    def backup(folder):
        calls.append("backup")
        return {"archive": name, "uploaded": True, "download_verified": True}

    def prune(folder, latest):
        calls.append("prune")
        assert latest == name
        return {"removed": 0}

    monkeypatch.setattr(sync, "refresh", refresh)
    monkeypatch.setattr(sync.archive, "backup", backup)
    monkeypatch.setattr(sync, "prune_local_archives", prune)
    assert sync.daily(tmp_path)["local_cleanup"] == {"removed": 0}
    assert calls == ["apply", "backup", "prune"]


@pytest.mark.parametrize("verified", [True, False])
def test_archive_daily_never_refreshes_or_prunes_unverified_backup(tmp_path, monkeypatch, verified):
    name = "20261101T000000Z-" + "a" * 32 + ".dump.age"
    monkeypatch.setattr(sync, "refresh", lambda *_: pytest.fail("Must not sync"))
    monkeypatch.setattr(sync, "endpoints", lambda: pytest.fail("Must not pin sync endpoints"))
    monkeypatch.setattr(sync.archive, "backup", lambda folder: {
        "archive": name, "uploaded": True, "download_verified": verified,
    })
    calls = []

    def prune(folder, latest):
        calls.append((folder, latest))
        return {"retention_days": 7, "removed": 0, "retained_unverified": 0}

    monkeypatch.setattr(sync, "prune_local_archives", prune)
    if verified:
        result = sync.archive_daily(tmp_path)
        assert result["local_cleanup"]["retention_days"] == 7
        assert calls == [(tmp_path, name)]
    else:
        with pytest.raises(checks.CheckFailed, match="local archives retained"):
            sync.archive_daily(tmp_path)
        assert calls == []


def test_archive_daily_uses_same_lock_as_existing_sync(tmp_path, monkeypatch):
    import fcntl

    monkeypatch.setattr(sync.archive, "backup", lambda *_: pytest.fail("Lock must prevent backup"))
    with (tmp_path / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            sync.archive_daily(tmp_path)
